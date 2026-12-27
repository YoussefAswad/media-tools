"""Re-encoded audio must stay in sync and complete, and a replaced source must survive.

Real tools on tiny files: every bug here passed the unit-level checks, because the *container*
looked right while the audio inside it did not.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from conftest import requires_tools
from mkvprune import cli
from mkvprune.errors import MkvPruneError
from mkvprune.probe import file_identity
from mkvprune.replace import finalize_output

pytestmark = requires_tools

BEEP_AT = 8.0


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, capture_output=True)


def _beep_time(path: Path) -> float:
    """When the beep is heard on the container's timeline."""
    res = subprocess.run(
        ["ffmpeg", "-hide_banner", "-copyts", "-i", str(path), "-map", "0:a:0", "-af",
         "aresample=async=1:first_pts=0,silencedetect=n=-30dB:d=1", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    )
    return float(re.findall(r"silence_end: ([0-9.]+)", res.stderr)[0])


@pytest.fixture
def parts(tmp_path: Path) -> tuple[Path, Path]:
    video, audio = tmp_path / "v.mkv", tmp_path / "a.mka"
    _ff("-f", "lavfi", "-i", "testsrc=s=160x120:r=24:d=12", "-c:v", "libx264", str(video))
    _ff("-f", "lavfi", "-i",
        f"aevalsrc='if(between(t,{BEEP_AT},{BEEP_AT}+1),0.5*sin(880*2*PI*t),0)':s=48000:d=12",
        "-af", "pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0", "-c:a", "flac", str(audio))
    return video, audio


def _prune(path: Path) -> int:
    return cli.main(["--audio", "all", "--subs", "all", "--no-progress", str(path)])


def test_a_gap_in_the_source_audio_is_kept(parts, tmp_path) -> None:
    video, audio = parts
    f = tmp_path / "gap.mkv"
    _ff("-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
        "-af", "aselect='not(between(t,2,5))'", "-c:a", "flac", str(f))
    before = _beep_time(f)
    assert _prune(f) == 0
    assert _beep_time(f) == pytest.approx(before, abs=0.05)


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_a_late_audio_start_is_kept(parts, tmp_path, ext) -> None:
    video, audio = parts
    f = tmp_path / f"late.{ext}"
    codec = ["-c:a", "copy"] if ext == "mkv" else ["-c:a", "aac", "-b:a", "300k"]
    _ff("-i", str(video), "-itsoffset", "2", "-i", str(audio), "-map", "0:v", "-map", "1:a",
        "-c:v", "copy", *codec, "-t", "12", str(f))
    before = _beep_time(f)
    assert before == pytest.approx(BEEP_AT + 2, abs=0.1)
    assert _prune(f) == 0
    assert _beep_time(f.with_suffix(".mkv")) == pytest.approx(before, abs=0.05)


def test_a_cut_off_encode_fails_verification(parts, tmp_path, monkeypatch) -> None:
    video, audio = parts
    f = tmp_path / "full.mkv"
    _ff("-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", str(f))
    original = f.read_bytes()
    real = cli.run_encode

    def truncated(job, **kw):
        real(job, **kw)
        data = Path(job.output_path).read_bytes()
        Path(job.output_path).write_bytes(data[: len(data) // 4])

    monkeypatch.setattr(cli, "run_encode", truncated)
    assert _prune(f) == cli.EXIT_VERIFY_FAILED
    assert f.read_bytes() == original


def test_an_upgrade_that_lands_mid_prune_is_not_overwritten(parts, tmp_path, monkeypatch) -> None:
    video, audio = parts
    f = tmp_path / "movie.mkv"
    _ff("-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", str(f))
    real = cli.run_mux

    def mux_then_upgrade(plan, **kw):
        real(plan, **kw)
        new = tmp_path / "import.partial"
        new.write_bytes(b"UPGRADE")
        os.replace(new, f)

    monkeypatch.setattr(cli, "run_mux", mux_then_upgrade)
    assert _prune(f) == cli.EXIT_ERROR
    assert f.read_bytes() == b"UPGRADE"
    assert not (tmp_path / "movie.tmp.mkv").exists()


def test_an_upgrade_during_the_cross_disk_copy_is_not_overwritten(tmp_path, monkeypatch) -> None:
    import mkvprune.replace as replace_mod

    src, tmp = tmp_path / "m.mkv", tmp_path / "scratch.mkv"
    src.write_bytes(b"OLD")
    tmp.write_bytes(b"PRUNED")
    identity = file_identity(str(src))
    real_copy = replace_mod.shutil.copyfile

    def copy_then_upgrade(a, b):
        real_copy(a, b)
        src.unlink()
        src.write_bytes(b"UPGRADE")

    monkeypatch.setattr(replace_mod, "same_filesystem", lambda *_: False)
    monkeypatch.setattr(replace_mod.shutil, "copyfile", copy_then_upgrade)
    with pytest.raises(MkvPruneError, match="source changed"):
        finalize_output(str(tmp), str(src), keep_original=False, source_identity=identity)
    assert src.read_bytes() == b"UPGRADE"
    assert not list(tmp_path.glob("*.mkvprune.part"))
