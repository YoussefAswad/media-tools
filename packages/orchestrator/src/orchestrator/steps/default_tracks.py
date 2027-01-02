"""Make the file start with the audio and subtitle the policy wants.

Flags are edited in place with mkvpropedit, which rewrites a few bytes of the header: no remux and
no second copy. The exception is a file that is still hardlinked to its download. An edit would
change the bytes being seeded, so that one gets its own copy first.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from mediacore.arr.languages import iso_for_arr_language
from mediacore.audit import FAIL, OK, SKIP
from mediacore.policy.defaults import choose_defaults, describe

from orchestrator.steps.base import InsufficientSpaceError, JobContext, StepResult
from orchestrator.titles import override_for

log = logging.getLogger(__name__)

_COPY_SUFFIX = ".flags.part"


def set_default_flags(path: str, flags: dict[int, bool]) -> None:
    """Write the default flag of each track id. Raises RuntimeError when mkvpropedit refuses."""
    argv = ["mkvpropedit", path]
    for track_id, on in sorted(flags.items()):
        # mkvpropedit counts tracks from 1, in the order mkvmerge numbers from 0
        argv += ["--edit", f"track:{track_id + 1}", "--set", f"flag-default={int(on)}"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    if done.returncode > 1:  # 1 is "done, with warnings"
        raise RuntimeError((done.stdout or done.stderr).strip()[-300:] or "mkvpropedit failed")


def _set_on_own_copy(path: str, flags: dict[int, bool]) -> None:
    size = os.path.getsize(path)
    if shutil.disk_usage(os.path.dirname(path) or ".").free < size * 1.1:
        raise InsufficientSpaceError("not enough free space to separate the file from its download")
    copy = path + _COPY_SUFFIX
    try:
        shutil.copy2(path, copy)
        set_default_flags(copy, flags)
        os.replace(copy, path)
    finally:
        Path(copy).unlink(missing_ok=True)


class DefaultTracksStep:
    name = "default-tracks"
    silent = False

    def applies(self, ctx: JobContext) -> bool:
        return ctx.services.config.policy.default_tracks and ctx.local_path.lower().endswith(".mkv")

    def run(self, ctx: JobContext) -> StepResult:
        path = ctx.local_path
        try:
            # never the shared probe: prune may have rewritten the file since it was taken
            probe = ctx.probe_fn(path)
            title, langs = self._title(ctx)
            wanted = choose_defaults(
                probe, ctx.services.config.policy, original_langs=langs, title=title)
            flags = wanted.changes(probe)
            if not flags:
                return self._result(SKIP, "already starts with the right tracks")
            if os.stat(path).st_nlink > 1:
                _set_on_own_copy(path, flags)
            else:
                set_default_flags(path, flags)
            ctx.probe = None
        except InsufficientSpaceError:
            raise
        except Exception as exc:  # the file still plays, only with the release's own defaults
            log.warning("default tracks not set for %s: %s", path, exc)
            return StepResult("default-tracks", "flags", FAIL, error=str(exc))
        return self._result(OK, describe(flags, probe))

    @staticmethod
    def _result(result: str, detail: str) -> StepResult:
        return StepResult("default-tracks", "flags", result, detail)

    @staticmethod
    def _title(ctx: JobContext) -> tuple[str | None, set[str] | None]:
        """The title as the arr has it, and its original language (None when unknown)."""
        titles = ctx.services.titles
        info = titles.lookup(ctx.local_path)
        name = (info.title if info else None) or ctx.event.title
        # An import says its language itself, and its title may be too new for the index.
        langs = override_for(ctx.services.config.policy, name) or iso_for_arr_language(
            ctx.event.original_language)
        return name, langs or titles.original_isos(ctx.local_path, name)
