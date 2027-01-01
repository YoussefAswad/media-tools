"""Renumber the episode on disk and re-register it with Sonarr.

Runs AFTER prune, so it moves a file that is already in its final form.
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Any

from mediacore.audit import FAIL, OK, SKIP
from mediacore.paths import to_remote
from mediacore.renumber.executor import execute_operations
from mediacore.renumber.models import FileOperation, ShowConfig
from mediacore.renumber.planner import EPISODE_PATTERN, destination, plan_operations

from orchestrator.episode_clash import clashes
from orchestrator.numbering import Numbered
from orchestrator.steps import shift_journal
from orchestrator.steps.base import DispatchError, JobContext, StepResult
from orchestrator.steps.shift_journal import PendingShift

log = logging.getLogger(__name__)


def _skip(why: str) -> StepResult:
    return StepResult("seasonal-shift", "shift", SKIP, why)


def _scan_single(file: Path):
    m = EPISODE_PATTERN.match(file.name)
    if m:
        yield file, m


class RenumberStep:
    """Sonarr only: shows with configured offsets, and with ``tmdb.renumber`` every new episode
    (see :mod:`orchestrator.numbering`). A failure *before* the move is
    non-fatal: it leaves a correctly pruned file under its original numbering, a worse name but
    not a broken library. After the move it fails the job, and the retry resumes at the import
    (see :mod:`orchestrator.steps.shift_journal`)."""

    name = "seasonal-shift"
    silent = False

    def applies(self, ctx: JobContext) -> bool:
        return ctx.event.app == "sonarr"  # Sonarr-only; the rest is pipeline membership

    def run(self, ctx: JobContext) -> StepResult:
        state_dir = ctx.services.config.audit.state_dir
        if ctx.pending_shift is not None:
            return self._finish(ctx, ctx.pending_shift)

        local_path = Path(ctx.local_path)
        shift: PendingShift | None = None
        try:
            op = self._by_number(ctx, ctx.numbered, local_path) if ctx.numbered else self._by_rule(ctx, local_path)
            if isinstance(op, StepResult):
                return op
            ops = [op]
            series_id = ctx.numbered.series["id"] if ctx.numbered else self._series_id(ctx, local_path)
            if series_id is None and ctx.services.arr_client("sonarr") is not None:
                # Moving it anyway would leave Sonarr pointing at a file that is gone, so it
                # marks the episode missing and grabs it again.
                return StepResult(
                    "seasonal-shift", "shift", SKIP, "no Sonarr series owns this path"
                )
            shift = PendingShift(
                job_id=ctx.job_id,
                source=op.source,
                destination=op.destination,
                season=op.season,
                episode=op.episode,
                series_id=series_id,
                # Capture the quality/release group Sonarr recorded for the ORIGINAL episode
                # before we move the file — Sonarr drops the file record once it's gone, and the
                # shifted filename carries no quality tokens to re-detect from.
                prefetch=self._sonarr_prefetch(ctx, op, series_id),
            )
            shift_journal.save(state_dir, shift)
            undo_file = state_dir / "undo" / f"{series_id}-{local_path.stem}.json"
            undo_file.parent.mkdir(parents=True, exist_ok=True)
            execute_operations(ops, undo_file)
        except Exception as exc:
            if shift is not None and shift.moved:
                raise DispatchError(f"shift of {local_path.name} was interrupted: {exc}") from exc
            # Nothing moved: a correctly pruned file under its original name, not a broken one.
            if shift is not None:
                shift_journal.clear(state_dir, shift)
            log.warning("seasonal-shift failed for %s: %s", local_path, exc)
            return StepResult("seasonal-shift", "shift", FAIL, error=str(exc))
        if ctx.numbered is not None:
            ctx.services.numbering.settled(ctx.numbered)
        return self._finish(ctx, shift)

    def _by_rule(self, ctx: JobContext, path: Path) -> FileOperation | StepResult:
        """The number in the file's name, moved by the show's offsets."""
        show = self._matching_show(ctx, ctx.event.title, path)
        if show is None:
            return _skip("no offset config for show")
        if not EPISODE_PATTERN.match(path.name):
            return _skip("filename not SxxExx")
        ops = plan_operations(show, lambda _p: _scan_single(path))
        return ops[0] if ops else _skip("no offset for this season")

    def _by_number(self, ctx: JobContext, n: Numbered, path: Path) -> FileOperation | StepResult:
        """The number of the episode itself, so it does not matter what the file is called now and
        a second run has nothing left to do."""
        numbering, answer = ctx.services.numbering, n.answer
        match, folder = EPISODE_PATTERN.match(path.name), numbering.folder(n.series)
        if match is None or folder is None:
            return _skip("filename not SxxExx")
        new = ctx.event.item_id is not None or ctx.event.raw.get("renumber")
        if answer.use is None:
            if new:
                numbering.wait(n)
            return _skip("TMDb does not have this episode yet")
        if (int(match[2]), int(match[3])) == answer.use:
            numbering.settled(n)
            return _skip("has the right number")
        if not new and answer.how != "rule":
            return _skip("only new episodes are renumbered")
        target = destination(folder, match, *answer.use)
        if taken := [p.name for p in clashes(target) if p != path]:
            return StepResult("seasonal-shift", "shift", FAIL, error=(
                f"{path.name} should be S{answer.use[0]:02}E{answer.use[1]:02}, "
                f"but that number is taken by {', '.join(taken)}. Nothing was renamed."))
        return FileOperation(source=path, destination=target, season=answer.own[0], episode=answer.own[1])

    def _finish(self, ctx: JobContext, shift: PendingShift) -> StepResult:
        """Tell Sonarr where the moved file is, then drop the note.

        Raises when Sonarr will not take it. By now the file is under a name Sonarr does not
        know, so carrying on as if it worked is how an episode goes missing; failing the job
        retries just this part, and dead-letters visibly if Sonarr keeps refusing.
        """
        try:
            self._sonarr_import(ctx, shift, Path(ctx.local_path) if ctx.pending_shift else shift.destination)
        except Exception as exc:
            log.warning("sonarr import failed for %s: %s", shift.destination.name, exc)
            raise DispatchError(
                f"{shift.destination.name} was renumbered but Sonarr did not import it: {exc}"
            ) from exc
        shift_journal.clear(ctx.services.config.audit.state_dir, shift)
        return StepResult(
            "seasonal-shift",
            "shift",
            OK,
            f"{shift.source.name} -> {shift.destination.name}",
            new_path=None if ctx.pending_shift else str(shift.destination),
        )

    def _matching_show(self, ctx: JobContext, title: str, path: Path) -> ShowConfig | None:
        """By the Sonarr title, else by the show folder. A re-run of a file already on disk
        synthesizes its event from a path alone, so it has no title to match on."""
        shows = ctx.services.config.shows
        if title:
            for show in shows:
                if show.name.lower() == title.lower():
                    return show
        for show in shows:
            if path.is_relative_to(show.path):
                return show
        return None

    def _series_id(self, ctx: JobContext, path: Path) -> int | None:
        """The webhook's series id, else the one Sonarr reports for the folder owning ``path``."""
        if ctx.event.item_id is not None:
            return ctx.event.item_id
        info = ctx.services.titles.lookup(str(path))
        return info.item_id if info and info.app == "sonarr" else None

    def _sonarr_prefetch(
        self, ctx: JobContext, op: Any, series_id: int | None
    ) -> dict[str, Any] | None:
        """Look up the Sonarr episode id + its current quality/release group, by the ORIGINAL
        (pre-shift) season/episode — that is how Sonarr tracks the episode."""
        client = ctx.services.arr_client("sonarr")
        if client is None or series_id is None:
            return None
        try:
            ep_id = client.get_episode_id(series_id, op.season, op.episode)  # type: ignore[attr-defined]
            ef = client.get_episode_file(ep_id)  # type: ignore[attr-defined]
            return {
                "episode_id": ep_id,
                "quality": ef.get("quality") if ef else None,
                "release_group": (ef.get("releaseGroup") if ef else None),
            }
        except Exception as exc:  # non-fatal
            log.warning("sonarr prefetch failed (S%02dE%02d): %s", op.season, op.episode, exc)
            return None

    def _sonarr_import(self, ctx: JobContext, shift: PendingShift, file: Path) -> None:
        """Re-register the shifted file with Sonarr under its ORIGINAL episode numbering,
        preserving the prefetched quality/release group, and wait for Sonarr to finish. Raises
        on failure. Mirrors the standalone seasonal-shift's refresh -> manual-import flow."""
        client = ctx.services.arr_client("sonarr")
        instance = ctx.services.arr_instance("sonarr")
        series_id, prefetch = shift.series_id, shift.prefetch
        if client is None or series_id is None:
            return
        # Let Sonarr notice the old file is gone before re-importing the shifted one.
        with contextlib.suppress(Exception):
            cmd = client.refresh(series_id)
            if isinstance(cmd, dict) and cmd.get("id"):
                client.wait_for_command(int(cmd["id"]))
        remote_dest = str(to_remote(instance, file)) if instance else str(file)
        ep_id = (
            prefetch.get("episode_id")
            if prefetch
            else client.get_episode_id(series_id, shift.season, shift.episode)  # type: ignore[attr-defined]
        )
        candidate = client.detect_file(  # type: ignore[attr-defined]
            series_id, remote_dest, shift.season, ep_id,
            quality=prefetch.get("quality") if prefetch else None,
            release_group=prefetch.get("release_group") if prefetch else None,
        )
        # Accepting the command only means Sonarr queued it.
        cmd = client.import_file(series_id, ep_id, candidate)  # type: ignore[attr-defined]
        if isinstance(cmd, dict) and cmd.get("id"):
            client.wait_for_command(int(cmd["id"]))
