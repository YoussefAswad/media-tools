"""Build and run the per-track ffmpeg audio encodes.

Each convert/compat action produces one standalone intermediate file. Language, track
name, and flags are NOT written here — they are applied at the mkvmerge mux step. Timing *is*
baked in here (see ``_TIMELINE_FILTER``), because the intermediate file cannot carry it.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from mkvprune.classify import AudioAction, format_bitrate
from mkvprune.errors import MkvPruneError
from mkvprune.probe import Track
from mkvprune.proc import format_command, run, run_streamed
from mkvprune.progress import ProgressBar

# canonical channel layout name for a given channel count, used when the source layout
# is unknown/unspecified so the encoder gets a defined mapping.
_CANONICAL_LAYOUT = {1: "mono", 2: "stereo", 3: "3.0", 4: "quad", 5: "5.0", 6: "5.1", 8: "7.1"}

_UNKNOWN_LAYOUTS = {"", "unknown", "none"}

# A raw .ac3 carries no timestamps, so anything the source expresses only as a timestamp — a
# late start, a gap in the middle — vanishes and every sound after it plays early. This bakes
# the timeline into the samples instead: silence from 0 to the first packet, and silence for
# any gap (over ffmpeg's 0.1 s threshold, so millisecond timestamp jitter is left alone).
# It also replaces mkvmerge's --sync for encoded tracks; applying both would delay them twice.
_TIMELINE_FILTER = "aresample=async=1:first_pts=0"

_PROGRESS_LINE = re.compile(r"^[a-z0-9_]+=\s*\S*$")


@lru_cache(maxsize=1)
def channel_layout_flag() -> str:
    """Return the ffmpeg channel-layout flag this build understands."""
    res = run(["ffmpeg", "-hide_banner", "-h", "full"], capture=True)
    text = f"{res.stdout}{res.stderr}"
    return "-ch_layout" if "-ch_layout " in text or "-ch_layout\n" in text else "-channel_layout"


@dataclass
class EncodeJob:
    source: Track
    action: AudioAction
    output_path: str
    command: list[str]
    file_index: int = 0  # mkvmerge input-file index in the mux (assigned by the planner)

    @property
    def is_added_compat(self) -> bool:
        return self.action.kind == "compat"


def output_filename(scratch_dir: str, stem: str, track_id: int, ext: str) -> str:
    return os.path.join(scratch_dir, f"{stem}.track{track_id}.{ext}")


def build_encode_job(
    input_path: str,
    stem: str,
    scratch_dir: str,
    track: Track,
    action: AudioAction,
) -> EncodeJob:
    """Construct the ffmpeg command for one convert/compat action."""
    if not action.is_encode:
        raise MkvPruneError(f"track {track.mkv_id} is not an encode action")

    out = output_filename(scratch_dir, stem, track.mkv_id, action.file_ext)
    cmd: list[str] = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-nostats",
        "-progress",
        "pipe:1",
        # keep the container's own timestamps: without this ffmpeg shifts the whole file so
        # that its earliest stream starts at 0
        "-copyts",
        "-i",
        input_path,
        "-map",
        f"0:{track.ffprobe_index}",
        "-vn",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-af",
        _TIMELINE_FILTER,
    ]

    if action.kind == "compat":
        # explicit downmix to 5.1 (6 ch) — never rely on the encoder silently downmixing
        cmd += ["-ac", "6"]
    else:
        layout = (track.channel_layout or "").lower()
        if layout in _UNKNOWN_LAYOUTS and track.channels in _CANONICAL_LAYOUT:
            cmd += [channel_layout_flag(), _CANONICAL_LAYOUT[track.channels]]

    if action.resample_to:
        cmd += ["-ar", str(action.resample_to)]

    assert action.target_codec and action.bitrate_bps
    cmd += ["-c:a", action.target_codec, "-b:a", format_bitrate(action.bitrate_bps), out]

    return EncodeJob(source=track, action=action, output_path=out, command=cmd)


def run_encode(
    job: EncodeJob,
    *,
    duration_s: float | None = None,
    progress: bool = False,
    verbose: bool = False,
    on_progress: Callable[[float], None] | None = None,
) -> None:
    """Execute one encode job, raising MkvPruneError on failure.

    ``on_progress`` (if given) is called with the encode fraction (0..1) as it advances,
    independent of the terminal progress bar — used to emit machine-readable progress.
    """
    label = f"encode t{job.source.mkv_id} -> {os.path.basename(job.output_path)}"
    if not progress:
        print(f"  {label}")
    bar = ProgressBar(label, enabled=progress)

    def _report(frac: float) -> None:
        bar.update(frac)
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, frac)))

    def on_line(line: str) -> None:
        if duration_s and line.startswith("out_time_us="):
            value = line.split("=", 1)[1].strip()
            with contextlib.suppress(ValueError):
                _report(int(value) / 1_000_000 / duration_s)
        elif line.strip() == "progress=end":
            _report(1.0)

    res = run_streamed(job.command, on_line=on_line, verbose=verbose)
    bar.finish(ok=res.returncode == 0)

    if res.returncode != 0:
        raise MkvPruneError(
            f"ffmpeg failed (exit {res.returncode}) encoding track {job.source.mkv_id}:\n"
            f"  {format_command(job.command)}\n{res.stdout.strip()}"
        )
    # ffmpeg exits 0 after skipping packets it could not decode. The verify step decides whether
    # the result is still complete; this only makes sure the damage is not silent.
    complaints = [
        ln.strip() for ln in res.stdout.splitlines()
        if ln.strip() and not _PROGRESS_LINE.match(ln.strip())
    ]
    if complaints:
        print(f"  warning: ffmpeg reported {len(complaints)} problem(s) decoding track "
              f"{job.source.mkv_id}; first: {complaints[0]}")
    if not os.path.exists(job.output_path) or os.path.getsize(job.output_path) == 0:
        raise MkvPruneError(
            f"ffmpeg produced no output for track {job.source.mkv_id}: {job.output_path}"
        )
