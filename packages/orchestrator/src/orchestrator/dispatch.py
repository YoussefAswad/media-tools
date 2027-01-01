"""What the worker runs for one claimed job.

Two shapes of job, and the dispatcher routes between them by ``kind``:

* the **per-file pipeline** (an arr webhook, or a re-run synthesized from a path) — an ordered
  registry of steps from :mod:`orchestrator.steps`, run by :class:`Pipeline`;
* a **library scan**, which has no event and no file to change, and so is its own handler.

:class:`Pipeline` owns everything that is the same for every step — timing, the audit record,
the per-action ntfy ping, following a path a step moved, and the closing status rollup — so a
new step is one class in ``steps/`` plus one line in ``steps.default_pipeline``, not an edit
here.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mediacore.arr.events import parse_event
from mediacore.audit import FAIL, OK, SKIP, ActionRecord
from mediacore.notify import PRIORITY_FAILURE, PRIORITY_STATUS
from mediacore.paths import to_local, to_remote
from mediacore.probe import probe as _default_probe
from mediacore.tmdb import parse_date

from orchestrator.episode_clash import clashes, episodes
from orchestrator.episode_number import Mismatch, SonarrEpisode, check, rule_for, same_title
from orchestrator.numbering import Numbered
from orchestrator.runner import run_mkvprune
from orchestrator.services import Services
from orchestrator.steps import (
    DispatchError,
    InsufficientSpaceError,
    JobContext,
    ProbeFn,
    PruneRunner,
    Step,
    StepResult,
    build_pipeline,
    shift_journal,
)

log = logging.getLogger(__name__)

#: job kinds the dispatcher routes on. The arr kinds both run the per-file pipeline; a library
#: scan is a different shape entirely (no event, no file to change).
ARR_EVENT = "arr_event"
RERUN = "rerun"
LIBRARY_SCAN = "library_scan"

__all__ = [
    "ARR_EVENT",
    "LIBRARY_SCAN",
    "RERUN",
    "DispatchError",
    "DispatchOutcome",
    "Dispatcher",
    "InsufficientSpaceError",
    "Pipeline",
    "StepResult",
    "rerun_payload",
]


def rerun_payload(app_name: str, path: str, *, renumber: bool = False) -> dict:
    """A synthetic Download event for a file already on disk. It has no arr item id, so the
    pipeline skips the post-prune rescan. ``renumber`` also lets it take the number TMDb has by
    now: a re-run for another reason leaves the name of a file you already have alone."""
    if app_name == "radarr":
        return {"app": app_name, "payload": {"eventType": "Download", "movieFile": {"path": path}}}
    return {"app": app_name, "payload": {
        "eventType": "Download", "episodeFile": {"path": path}, "series": {"title": ""}, "renumber": renumber}}


@dataclass
class DispatchOutcome:
    label: str
    steps: list[StepResult] = field(default_factory=list)
    final_local_path: str | None = None


class Pipeline:
    """Runs an ordered list of steps over one file."""

    def __init__(self, services: Services, steps: list[Step]) -> None:
        self.services = services
        self.steps = steps

    def run(self, ctx: JobContext, *, set_step=None) -> DispatchOutcome:
        outcome = DispatchOutcome(label=ctx.event.label)
        for step in self.steps:
            if not step.applies(ctx):
                continue
            # Silent steps stay out of the job row as well as the rollup: the ledger snapshot
            # and the Jellyfin refresh are over in milliseconds, and flashing them as the
            # current step would only make the row flicker.
            if set_step and not step.silent:
                set_step(step.name)
            t0 = time.monotonic()
            result = step.run(ctx)
            result.duration_ms = int((time.monotonic() - t0) * 1000)

            ctx.results.append(result)
            if not step.silent:
                outcome.steps.append(result)
            self._record(ctx, result)
            if result.new_path:
                ctx.local_path = result.new_path

        outcome.final_local_path = ctx.local_path
        self._status_rollup(ctx, outcome)
        self._warn_clash(ctx)
        self._warn_number(ctx)
        return outcome

    # --- bookkeeping the steps don't do themselves -----------------------------------
    def _record(self, ctx: JobContext, step: StepResult) -> None:
        path = ctx.local_path
        mtime = os.path.getmtime(path) if path and os.path.exists(path) else None
        self.services.audit.record(
            ActionRecord(
                tool=step.tool,
                action=step.action,
                result=step.result,
                app=ctx.event.app,
                event_type=ctx.event.event_type,
                path=path,
                mtime=mtime,
                after={"detail": step.detail} if step.detail else None,
                error=step.error,
                job_id=ctx.job_id,
                duration_ms=step.duration_ms,
            )
        )
        if step.result != SKIP:
            self._notify_step(ctx, step)

    def _notify_step(self, ctx: JobContext, step: StepResult) -> None:
        event = ctx.event
        pri = PRIORITY_FAILURE if step.result == FAIL else PRIORITY_STATUS
        tag = "rotating_light" if step.result == FAIL else "gear"
        self.services.notify.send(
            "job-step",
            title=f"{event.label} - {step.tool}",
            body=f"**{step.action}**: {step.result}\n\n{step.detail or step.error or ''}",
            tags=[event.app, tag],
            priority=pri,
            job_id=ctx.job_id,
            path=ctx.local_path,
        )

    def _warn_clash(self, ctx: JobContext) -> None:
        """Say so when the file ended up under a number the show already uses. Checked last, on
        the final name: renumbering is what puts most episodes where they belong."""
        if ctx.event.app != "sonarr":
            return
        try:
            others = clashes(ctx.local_path)
        except OSError as exc:
            log.warning("episode clash check failed for %s: %s", ctx.local_path, exc)
            return
        if not others:
            return
        name = os.path.basename(ctx.local_path)
        log.warning("%s has the same episode number as %s", name, ", ".join(o.name for o in others))
        self.services.notify.send(
            "episode-clash",
            title=f"{ctx.event.label} - episode number already taken",
            body="\n".join([
                f"- new: {name}",
                *(f"- already there: {o.name}" for o in others),
                "",
                "Jellyfin shows them as one episode until one of the files is renamed.",
            ]),
            tags=[ctx.event.app, "warning"],
            priority=PRIORITY_FAILURE,
            job_id=ctx.job_id,
            path=ctx.local_path,
        )

    def _warn_number(self, ctx: JobContext) -> None:
        """Say so when TMDb has the episode under another number. Only advice: it is not worth
        failing a finished job, and a wrong guess must not move a file."""
        if ctx.event.app != "sonarr" or (self.services.tmdb is None and ctx.numbered is None):
            return
        try:
            result = self._mismatch(ctx, ctx.numbered) if ctx.numbered else self._check_number(ctx)
        except Exception as exc:
            log.warning("episode number check failed for %s: %s", ctx.local_path, type(exc).__name__)
            return
        if result is None:
            return
        name, wrong = os.path.basename(ctx.local_path), result.found
        log.warning("%s does not match TMDb: %s", name, result)
        if wrong is None:
            lines = ["- TMDb does not list this number, and no episode with this title or date.",
                     "", "TMDb may just be behind. Check again in a few days."]
        else:
            lines = [f"- TMDb: S{wrong.season:02}E{wrong.number:02} {wrong.title}", ""]
            if result.by_date:
                lines.append("Only the air date matches, not the title, so check it first.")
            lines += (
                [f"Rule for this show under `shows`: `{result.rule}`",
                 "Save it in Settings, then run the episode again from the Library tab."]
                if result.rule else ["No rule can do this one: rename the file by hand."]
            )
        self.services.notify.send(
            "episode-number",
            title=f"{ctx.event.label} - TMDb has another episode number",
            body="\n".join([f"- file: {name}", *lines]),
            tags=["sonarr", "warning"],
            priority=PRIORITY_FAILURE,
            job_id=ctx.job_id,
            path=ctx.local_path,
        )

    def _mismatch(self, ctx: JobContext, n: Numbered) -> Mismatch | None:
        """What the renumber step left for a person to decide. Nothing for an episode TMDb does not
        have yet: that one is looked up again every day."""
        answer, mine = n.answer, episodes(os.path.basename(ctx.local_path))
        if answer.how == "rule" or not mine or any(
                r.tool == "seasonal-shift" and r.result == FAIL for r in ctx.results):
            return None
        found = answer.found
        if found is None or answer.how in ("down", "unsure") or (found.season, found.number) in mine:
            return None
        want = SonarrEpisode(*answer.own, n.episode.get("title") or "", parse_date(n.episode.get("airDate")))
        return Mismatch(found, rule_for(want, found), answer.how == "guess" and not same_title(want.title, found.title))

    def _check_number(self, ctx: JobContext) -> Mismatch | None:
        client, instance = self.services.arr_client("sonarr"), self.services.arr_instance("sonarr")
        info = self.services.titles.lookup(ctx.local_path)
        series_id = ctx.event.item_id or (info.item_id if info and info.app == "sonarr" else None)
        numbers = episodes(os.path.basename(ctx.local_path))
        if client is None or series_id is None or not numbers:
            return None
        remote = str(to_remote(instance, Path(ctx.local_path))) if instance else ctx.local_path
        linked = client.episodes_of_file(series_id, remote)  # type: ignore[attr-defined]
        show_id = client.series(series_id).get("tmdbId")  # type: ignore[attr-defined]
        if not linked or not show_id:
            return None
        listed = self.services.tmdb.episodes(show_id)  # type: ignore[union-attr]
        if not listed:
            return None
        first = min(linked, key=lambda e: (e["seasonNumber"], e["episodeNumber"]))
        want = SonarrEpisode(
            first["seasonNumber"], first["episodeNumber"], first.get("title") or "",
            parse_date(first.get("airDate")),
        )
        return check(want, min(numbers), listed)

    def _status_rollup(self, ctx: JobContext, outcome: DispatchOutcome) -> None:
        event = ctx.event
        # The per-step pings, when switched on, already said all of this one step at a time.
        if self.services.config.notifications.rule("job-step").enabled:
            return
        any_fail = any(s.result == FAIL for s in outcome.steps)
        did_something = any(s.result == OK for s in outcome.steps)
        if not any_fail and not did_something:
            return  # everything skipped; stay quiet
        lines = [
            f"- {s.tool}: {s.result}" + (f" - {s.detail or s.error or ''}").rstrip(" -")
            for s in outcome.steps
        ]
        self.services.notify.send(
            "job-success",
            title=event.label,
            body="\n".join(lines),
            tags=[event.app, "rotating_light" if any_fail else "white_check_mark"],
            priority=PRIORITY_FAILURE if any_fail else PRIORITY_STATUS,
            job_id=ctx.job_id,
            path=ctx.local_path,
        )


class Dispatcher:
    def __init__(
        self,
        services: Services,
        *,
        probe_fn: ProbeFn | None = None,
        prune_runner: PruneRunner | None = None,
        steps: list[Step] | None = None,
    ) -> None:
        self.services = services
        self.probe_fn: ProbeFn = probe_fn or _default_probe
        self.prune_runner: PruneRunner = prune_runner or run_mkvprune
        self._steps = steps

    @property
    def pipeline(self) -> Pipeline:
        """The pipeline is config: `pipeline.steps` names the steps, in order. Built from the
        config of the moment, so a saved change applies to the next job; one already running
        keeps what it started with. An explicit list still wins, which is what lets a test run
        one step on its own."""
        steps = self._steps
        if steps is None:
            steps = build_pipeline(self.services.config.pipeline.steps)
        return Pipeline(self.services, steps)

    def dispatch(
        self,
        job_id: str,
        payload: dict[str, Any],
        *,
        kind: str = ARR_EVENT,
        set_step=None,
        set_progress=None,
    ) -> DispatchOutcome:
        if kind == LIBRARY_SCAN:
            return self._library_scan(
                job_id, payload, set_step=set_step, set_progress=set_progress
            )
        return self._per_file(
            job_id, payload, set_step=set_step, set_progress=set_progress
        )

    # --- the per-file pipeline -------------------------------------------------------
    def _per_file(
        self, job_id: str, payload: dict[str, Any], *, set_step=None, set_progress=None
    ) -> DispatchOutcome:
        event = parse_event(payload["app"], payload["payload"])
        remote_path = event.primary_path()
        if remote_path is None:
            raise DispatchError("event has no file path")
        instance = self.services.arr_instance(event.app)
        local_path = str(to_local(instance, remote_path)) if instance else remote_path

        pending = shift_journal.find_moved(
            self.services.config.audit.state_dir, job_id, local_path
        )
        if pending is not None:
            log.info("job %s: resuming the shift to %s", job_id, pending.destination)
            local_path = str(pending.destination)

        pipeline = self.pipeline
        ctx = JobContext(
            services=self.services,
            job_id=job_id,
            event=event,
            local_path=local_path,
            probe_fn=self.probe_fn,
            prune_runner=self.prune_runner,
            set_progress=set_progress,
            steps=tuple(s.name for s in pipeline.steps),
            pending_shift=pending,
        )
        if event.app == "sonarr" and self.services.numbering.on and pending is None:
            ctx.numbered = self._number(ctx)
            self._relabel(ctx)
        return pipeline.run(ctx, set_step=set_step)

    def _number(self, ctx: JobContext) -> Numbered | None:
        instance, event = self.services.arr_instance("sonarr"), ctx.event
        info = self.services.titles.lookup(ctx.local_path) if event.item_id is None else None
        series_id = event.item_id or (info.item_id if info and info.app == "sonarr" else None)
        if series_id is None:
            return None
        remote = str(to_remote(instance, Path(ctx.local_path))) if instance else ctx.local_path
        try:
            return self.services.numbering.of_file(series_id, remote, event.raw.get("episodes") or [])
        except Exception as exc:
            log.warning("episode number of %s: %s", ctx.local_path, type(exc).__name__)
            return None

    def _relabel(self, ctx: JobContext) -> None:
        """Call the job by the number the file gets, on the pages and in the notifications."""
        if ctx.numbered is None or ctx.numbered.answer.use is None or not ctx.event.title:
            return
        season, number = ctx.numbered.answer.use
        label = re.sub(r"S\d{2,}E\d{2,}$", f"S{season:02}E{number:02}", ctx.event.label)
        if label != ctx.event.label:
            ctx.event.label = label
            self.services.queue.set_label(ctx.job_id, label)

    # --- the library scan ------------------------------------------------------------
    def _library_scan(
        self, job_id: str, payload: dict[str, Any], *, set_step=None, set_progress=None
    ) -> DispatchOutcome:
        """Refresh the Library tab's index of files already on disk.

        Read-only by construction: it probes and calls ``decide()``, and never touches a media
        file. Enqueueing the work it finds is a separate, explicit act from the Library tab.
        """
        from orchestrator import library as lib

        root = payload.get("root") or None
        full = bool(payload.get("full"))
        label = f"library scan{f' — {root}' if root else ''}"
        if set_step:
            set_step("scan")
        t0 = time.monotonic()
        stats = lib.scan(
            self.services,
            full=full,
            root=root,
            probe_fn=self.probe_fn,
            on_progress=set_progress,
        )
        step = StepResult(
            "library",
            "scan",
            FAIL if stats.unreadable else OK,
            stats.summary(),
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        self.services.audit.record(
            ActionRecord(
                tool=step.tool,
                action=step.action,
                result=step.result,
                path=root,
                after={"detail": step.detail},
                job_id=job_id,
                duration_ms=step.duration_ms,
            )
        )
        self.services.notify.send(
            "library-scan",
            title=label,
            body=stats.summary(),
            tags=["card_index_dividers"],
            priority=PRIORITY_STATUS,
            job_id=job_id,
        )
        return DispatchOutcome(label=label, steps=[step])
