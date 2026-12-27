"""The record of a renumber that has started but that Sonarr has not confirmed yet.

Moving the file and telling Sonarr are two separate acts, and the second waits on Sonarr for up
to several minutes. A container restart or an unreachable Sonarr in between used to leave the
episode under its new name with nobody knowing: the retried job looked for the old path, failed
to find it, and finished "done", while Sonarr marked the episode missing and could grab it again.

So the intent is written down before the move and erased once Sonarr has confirmed the import.
Whatever happens in between, the next run finds the note and finishes the job.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)


class PendingShift(BaseModel):
    job_id: str
    source: Path
    destination: Path
    #: the ORIGINAL numbering, which is how Sonarr tracks the episode
    season: int
    episode: int
    series_id: int | None = None
    #: episode id, quality and release group, read from Sonarr before the move made it forget
    prefetch: dict[str, Any] | None = None

    @property
    def moved(self) -> bool:
        return self.destination.exists() and not self.source.exists()


def _dir(state_dir: Path) -> Path:
    return state_dir / "shift-pending"


def save(state_dir: Path, shift: PendingShift) -> None:
    folder = _dir(state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{shift.job_id}.tmp"
    tmp.write_text(shift.model_dump_json(indent=2))
    tmp.replace(folder / f"{shift.job_id}.json")


def clear(state_dir: Path, shift: PendingShift) -> None:
    (_dir(state_dir) / f"{shift.job_id}.json").unlink(missing_ok=True)


def find_moved(state_dir: Path, job_id: str, path: str) -> PendingShift | None:
    """The unconfirmed move this job should finish, if there is one.

    Matched by job for a requeue or retry, and by either path for a new job about the same
    file, so re-running the episode from the Library tab repairs it too. A note whose move never
    happened is ignored: the file is still at its source and the normal path handles it.
    """
    for note in sorted(_dir(state_dir).glob("*.json")):
        try:
            shift = PendingShift.model_validate_json(note.read_text())
        except (OSError, ValidationError) as exc:
            log.warning("unreadable shift note %s: %s", note, exc)
            continue
        if shift.moved and (
            shift.job_id == job_id or path in (str(shift.source), str(shift.destination))
        ):
            return shift
    return None
