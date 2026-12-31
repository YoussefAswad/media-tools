"""Host CPU / RAM / temperature / network, read straight from the kernel (read-only, best-effort).

``/proc`` in a container already describes the host's CPU, memory and uptime, and ``/sys`` its
temperature sensors, so none of that needs extra access. Network interfaces are the exception:
``/sys/class/net`` lists those of the network namespace it was mounted in. Bind-mount the host's
``/sys`` read-only and pass it as ``sys_path`` to see the real ones; otherwise network reads as 0.

CPU load and network speed are differences between two readings, so each snapshot covers the time
since the previous one.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

#: hwmon drivers that report the processor's own temperature (AMD, Intel, ARM boards)
CPU_SENSORS = {"k10temp", "zenpower", "coretemp", "cpu_thermal"}
#: how long the very first snapshot waits for something to compare with
FIRST_GAP_S = 1.0


@dataclass
class SystemSnapshot:
    cpu_load: float  # average % across cores
    cpu_temp: float | None  # hottest CPU sensor (°C), None if the host exposes none
    core_count: int
    mem_used: int
    mem_total: int
    net_up: int  # bytes/sec
    net_down: int  # bytes/sec
    uptime_s: float | None
    cpu_model: str

    @property
    def mem_pct(self) -> float:
        return (self.mem_used / self.mem_total * 100) if self.mem_total else 0.0


@dataclass
class _Counters:
    at: float
    cpu_busy: int
    cpu_total: int
    nics: dict[str, tuple[int, int]]  # interface -> bytes received, bytes sent


class HostClient:
    def __init__(self, sys_path: str = "/sys", *, proc_path: str = "/proc") -> None:
        self.sys = Path(sys_path)
        self.proc = Path(proc_path)
        self._last: _Counters | None = None

    def snapshot(self) -> SystemSnapshot | None:
        """The host's state, or None if ``/proc`` cannot be read. Sensors and network are
        tolerated individually (they fall back to None/0)."""
        try:
            if self._last is None:
                self._last = self._counters()
                time.sleep(FIRST_GAP_S)
            before, now = self._last, self._counters()
            self._last = now
            mem = self._meminfo()
            model, cores = self._cpu_info()
            uptime = float((self.proc / "uptime").read_text().split()[0])
        except (OSError, ValueError, IndexError, KeyError) as exc:
            log.warning("reading host stats from %s failed: %s", self.proc, exc)
            return None
        ticks = now.cpu_total - before.cpu_total
        down, up = _net_speed(before, now)
        return SystemSnapshot(
            cpu_load=round((now.cpu_busy - before.cpu_busy) / ticks * 100, 1) if ticks > 0 else 0.0,
            cpu_temp=self._cpu_temp(),
            core_count=cores,
            mem_used=mem["MemTotal"] - mem["MemAvailable"],
            mem_total=mem["MemTotal"],
            net_up=up,
            net_down=down,
            uptime_s=uptime,
            cpu_model=model,
        )

    def _counters(self) -> _Counters:
        # cpu  user nice system idle iowait irq softirq steal guest guest_nice
        # guest time is already counted in user/nice, so only the first eight add up to the total
        fields = (self.proc / "stat").read_text().split("\n", 1)[0].split()
        ticks = [int(x) for x in fields[1:9]]
        idle = ticks[3] + ticks[4]
        return _Counters(time.monotonic(), sum(ticks) - idle, sum(ticks), self._nics())

    def _nics(self) -> dict[str, tuple[int, int]]:
        """Counters of the physical interfaces: those backed by a device. Bridges, VPNs and
        containers' interfaces are not, and would count the same traffic again."""
        found = {}
        try:
            for nic in (self.sys / "class/net").iterdir():
                if (nic / "device").exists():
                    stats = nic / "statistics"
                    found[nic.name] = (
                        int((stats / "rx_bytes").read_text()),
                        int((stats / "tx_bytes").read_text()),
                    )
        except (OSError, ValueError) as exc:
            log.debug("reading network counters failed: %s", exc)
        return found

    def _meminfo(self) -> dict[str, int]:
        """/proc/meminfo in bytes."""
        out = {}
        for line in (self.proc / "meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if value.endswith("kB"):
                out[key] = int(value.split()[0]) * 1024
        return out

    def _cpu_info(self) -> tuple[str, int]:
        model, cores = "", 0
        for line in (self.proc / "cpuinfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "processor":
                cores += 1
            elif key.strip() == "model name" and not model:
                model = value.strip()
        return model, cores

    def _cpu_temp(self) -> float | None:
        temps = []
        for sensor in self.sys.glob("class/hwmon/hwmon*"):
            try:
                if (sensor / "name").read_text().strip() not in CPU_SENSORS:
                    continue
            except OSError:
                continue
            for reading in sensor.glob("temp*_input"):
                try:
                    temps.append(int(reading.read_text()) / 1000)
                except (OSError, ValueError):
                    continue  # a sensor that is asleep or gone
        return round(max(temps), 1) if temps else None


def _net_speed(before: _Counters, now: _Counters) -> tuple[int, int]:
    """Bytes per second received and sent. An interface that is new, or whose counter went back
    (it was reset), is left out until the next reading."""
    seconds = now.at - before.at
    if seconds <= 0:
        return 0, 0
    down = up = 0
    for name, (rx, tx) in now.nics.items():
        old_rx, old_tx = before.nics.get(name, (rx, tx))
        if rx >= old_rx and tx >= old_tx:
            down += rx - old_rx
            up += tx - old_tx
    return int(down / seconds), int(up / seconds)
