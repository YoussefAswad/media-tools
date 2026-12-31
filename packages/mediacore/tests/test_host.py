from __future__ import annotations

import pytest
from mediacore import host
from mediacore.host import HostClient, SystemSnapshot


def _write(path, text) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{text}\n")


def _nic(sys, name, rx, tx, physical=True) -> None:
    _write(sys / f"class/net/{name}/statistics/rx_bytes", rx)
    _write(sys / f"class/net/{name}/statistics/tx_bytes", tx)
    if physical:
        (sys / f"class/net/{name}/device").mkdir(exist_ok=True)


def _stat(proc, user, idle, iowait=0, guest=0) -> None:
    _write(proc / "stat", f"cpu  {user} 0 0 {idle} {iowait} 0 0 0 {guest} 0\ncpu0 1 1 1 1")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A fake host. Every look at the clock is 10 seconds after the previous one."""
    proc, sys = tmp_path / "proc", tmp_path / "sys"
    _stat(proc, 100, 900)
    _write(proc / "meminfo", "MemTotal: 16000 kB\nMemFree: 1000 kB\nMemAvailable: 12000 kB\n"
                             "HugePages_Total: 0")
    _write(proc / "cpuinfo", "processor : 0\nmodel name : Zeta 9\n\nprocessor : 1\n"
                             "model name : Zeta 9")
    _write(proc / "uptime", "944074.12 1.0")
    _write(sys / "class/hwmon/hwmon0/name", "nvme")
    _write(sys / "class/hwmon/hwmon0/temp1_input", 99000)
    _write(sys / "class/hwmon/hwmon1/name", "k10temp")
    _write(sys / "class/hwmon/hwmon1/temp1_input", 70000)
    _write(sys / "class/hwmon/hwmon1/temp3_input", 75625)
    _nic(sys, "eth7", 1000, 500)
    _nic(sys, "br-0", 1000, 500, physical=False)
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(host.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(host.time, "sleep", lambda s: None)
    client = HostClient(str(sys), proc_path=str(proc))
    client.snapshot()
    return client, proc, sys


def test_snapshot_full(fake) -> None:
    client, proc, sys = fake
    _stat(proc, 125, 965, iowait=10)  # 25 busy out of 100; waiting for a disk is not busy
    _nic(sys, "eth7", 21_000, 5_500)
    _nic(sys, "br-0", 99_000, 99_000, physical=False)
    s = client.snapshot()
    assert s is not None
    assert s.cpu_load == 25.0
    assert s.cpu_temp == 75.6  # hottest CPU sensor, not the hotter drive
    assert s.core_count == 2 and s.cpu_model == "Zeta 9"
    assert s.mem_total == 16000 * 1024 and s.mem_used == 4000 * 1024
    assert s.mem_pct == 25.0
    assert (s.net_down, s.net_up) == (2_000, 500)  # per second, physical interface only
    assert s.uptime_s == 944074.12


def test_guest_time_is_not_counted_twice(fake) -> None:
    client, proc, _sys = fake
    _stat(proc, 150, 950, guest=50)  # the kernel includes guest time in user time
    s = client.snapshot()
    assert s is not None and s.cpu_load == 50.0


def test_first_snapshot_waits_for_a_second_reading(fake, monkeypatch) -> None:
    _client, proc, sys = fake
    monkeypatch.setattr(host.time, "sleep", lambda s: _stat(proc, 190, 910))
    s = HostClient(str(sys), proc_path=str(proc)).snapshot()
    assert s is not None and s.cpu_load == 90.0  # not the average since boot


def test_no_time_passed(fake) -> None:
    s = fake[0].snapshot()  # same counters as before
    assert s is not None and s.cpu_load == 0.0 and s.net_up == 0


def test_reset_and_new_interfaces_are_skipped_once(fake) -> None:
    client, _proc, sys = fake
    _nic(sys, "eth7", 10, 10)
    _nic(sys, "usb0", 5_000_000, 5_000_000)
    s = client.snapshot()
    assert s is not None and (s.net_down, s.net_up) == (0, 0)
    _nic(sys, "eth7", 1_010, 10)
    s = client.snapshot()
    assert s is not None and s.net_down == 100


def test_unreadable_proc(tmp_path) -> None:
    assert HostClient(str(tmp_path), proc_path=str(tmp_path / "nope")).snapshot() is None


def test_missing_sensors_and_network(fake, tmp_path) -> None:
    _client, proc, _sys = fake
    s = HostClient(str(tmp_path / "nope"), proc_path=str(proc)).snapshot()
    assert s is not None
    assert s.cpu_temp is None and s.net_up == 0 and s.net_down == 0


def test_mem_pct_zero_total() -> None:
    s = SystemSnapshot(0, None, 0, 100, 0, 0, 0, None, "")
    assert s.mem_pct == 0.0  # no division by zero
