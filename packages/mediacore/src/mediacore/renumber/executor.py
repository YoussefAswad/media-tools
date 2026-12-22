from __future__ import annotations

import errno
import logging
from pathlib import Path

from mediacore.renumber.models import FileOperation, UndoEntry

log = logging.getLogger(__name__)


def _remove_if_empty(folder: Path) -> None:
    """Drop a season folder whose last file just moved out; Sonarr recreates it when needed.

    ``rmdir`` itself is the emptiness check: it is atomic and refuses a folder with anything in
    it, so an episode landing at the same moment is never at risk. Never raises — the files have
    already moved, and the caller still has to tell Sonarr where they went.
    """
    try:
        folder.rmdir()
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
            log.warning("could not remove emptied folder %s: %s", folder, exc)
    else:
        log.info("removed emptied folder %s", folder)


def execute_operations(operations: list[FileOperation], undo_file: Path) -> None:
    """Apply the planned renames, writing an undo journal as it goes.

    The undo file is written by the caller's chosen path (the orchestrator keeps one per item
    under its state dir) — there is no implicit XDG location, because the only caller is a
    service with its own state directory.

    Refuses, before moving anything, when a destination is already taken: ``Path.rename``
    silently replaces it on POSIX, and the file it would replace is another episode's import.

    A source folder left empty by the moves is removed. Undoing a journal therefore has to
    recreate the original parent first.
    """
    for op in operations:
        if op.destination.exists() and op.destination != op.source:
            raise FileExistsError(f"destination already exists: {op.destination}")

    undo_entries: list[UndoEntry] = []

    for op in operations:

        op.destination.parent.mkdir(parents=True, exist_ok=True)

        op.source.rename(op.destination)

        undo_entries.append(
            UndoEntry(
                source=op.destination,
                destination=op.source,
            )
        )

    undo_file.write_text(
        "[\n" + ",\n".join(e.model_dump_json(indent=2) for e in undo_entries) + "\n]"
    )

    for folder in {op.source.parent for op in operations}:
        _remove_if_empty(folder)
