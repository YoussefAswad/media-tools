"""Single background worker: claim a job, run the dispatch pipeline, handle retry/dead-letter.

Also runs lightweight periodic maintenance (retention pruning, dead-letter revive, quota alerts)
on this same thread between job claims. Monitoring has a second thread, started and stopped with
this one, because a job can run for hours; the shared connection serializes the two. A monotonic heartbeat lets the app report real worker liveness on ``/readyz``.
"""

from __future__ import annotations

import datetime as _dt
import logging
import threading
import time
from pathlib import Path

from mediacore.notify import PRIORITY_FAILURE, PRIORITY_STATUS
from mediacore.paths import to_local

from orchestrator.dispatch import (
    ARR_EVENT,
    LIBRARY_SCAN,
    RERUN,
    Dispatcher,
    InsufficientSpaceError,
    rerun_payload,
)
from orchestrator.monitor import MonitorSource, SourceSnapshot
from orchestrator.monitor.updates import last_due, pending
from orchestrator.queue import DEAD, PROCESSING, QUEUED
from orchestrator.services import Services
from orchestrator.util import human_bytes
from orchestrator.wan_usage import fold_identities, reconcile

#: meta key holding the last UTC day the WAN record was reconciled against ``metrics``.
WAN_RECONCILED_KEY = "wan_reconciled_day"

#: meta key holding the day the last weekly update message was due.
UPDATES_NOTIFIED_KEY = "updates_notified_due"

#: meta key holding the day the last weekly library scan was due.
LIBRARY_SCAN_KEY = "library_scan_due"

log = logging.getLogger(__name__)


class Worker(threading.Thread):
    def __init__(
        self,
        services: Services,
        dispatcher: Dispatcher | None = None,
        *,
        poll_interval: float = 1.0,
        healthy_after_s: float = 30.0,
    ) -> None:
        super().__init__(name="orchestrator-worker", daemon=True)
        self.services = services
        self.dispatcher = dispatcher or Dispatcher(services)
        self.poll_interval = poll_interval
        self.healthy_after_s = healthy_after_s
        self._halt = threading.Event()  # not `_stop`: Thread has a method by that name
        self._busy = False
        self.last_beat = time.monotonic()
        self._last_maintenance = 0.0  # run maintenance on the first idle tick
        #: source name -> monotonic time of its last collection. Empty, so every source is
        #: sampled on the first idle tick.
        self._last_collect: dict[str, float] = {}

    def stop(self) -> None:
        self._halt.set()

    def healthy(self) -> bool:
        """True when the loop is live: the thread is running AND it is either mid-job or has ticked
        recently. A long-running prune keeps ``_busy`` set, so a legitimate multi-minute mux does
        not read as unhealthy (which could otherwise get the container killed mid-prune)."""
        if not self.is_alive():
            return False
        if self._busy:
            return True
        return (time.monotonic() - self.last_beat) <= self.healthy_after_s

    def _monitor(self) -> None:
        """Sample the monitored sources for as long as the worker runs, on a thread of their own:
        a prune can hold the job loop for hours, and alerts have to keep coming through it."""
        while not self._halt.is_set():
            try:
                self._maybe_collect()
            except Exception as exc:  # never let the thread die silently
                log.exception("monitoring error: %s", exc)
            self._halt.wait(self.poll_interval)

    def run(self) -> None:
        log.info("worker started")
        threading.Thread(target=self._monitor, name="orchestrator-monitor", daemon=True).start()
        while not self._halt.is_set():
            self.last_beat = time.monotonic()
            try:
                self._maybe_maintain()
                job = self.services.queue.claim_next()
            except Exception as exc:  # never let the loop thread die silently
                log.exception("worker loop error: %s", exc)
                self._halt.wait(self.poll_interval)
                continue
            if job is None:
                self._halt.wait(self.poll_interval)
                continue
            self._busy = True
            try:
                self._process_one(job.id, job.payload, job.label, job.kind)
            finally:
                self._busy = False
        log.info("worker stopped")

    # --- job handling ---------------------------------------------------------------
    def _process_one(
        self, job_id: str, payload: dict, label: str | None, kind: str = ARR_EVENT
    ) -> None:
        try:
            self.dispatcher.dispatch(
                job_id,
                payload,
                kind=kind,
                set_step=lambda s: self.services.queue.set_step(job_id, s),
                set_progress=lambda pct, note: self.services.queue.set_progress(job_id, pct, note),
            )
            self.services.queue.mark_done(job_id)
        except InsufficientSpaceError as exc:
            # Not enough disk to prune: defer (long backoff, no attempt consumed) so the job waits
            # for space to free up instead of dead-lettering. Alert once.
            backoff = self.services.config.pipeline.low_space_backoff_s
            self.services.queue.defer(job_id, backoff, note=f"low disk space: {exc}")
            log.warning("job %s deferred for low disk space: %s", job_id, exc)
            self.services.notify.send(
                "job-deferred",
                title=f"{label or job_id} - low disk space",
                body=f"Prune deferred (retrying in ~{backoff // 60} min):\n\n{exc}",
                tags=["floppy_disk", "warning"],
                priority=PRIORITY_FAILURE,
                job_id=job_id,
            )
        except Exception as exc:
            status = self.services.queue.mark_failed(job_id, str(exc))
            log.warning("job %s failed (%s): %s", job_id, status, exc)
            if status == DEAD:
                # once_per: job by default — a dead job that the auto-revive picks up and that
                # dies again is the same failure, and used to notify twice (60 messages for 30
                # files in one measured window).
                self.services.notify.send(
                    "job-failed",
                    title=f"{label or job_id} - failed",
                    body=f"Job dead-lettered after retries:\n\n```\n{exc}\n```",
                    tags=["rotating_light"],
                    priority=PRIORITY_FAILURE,
                    job_id=job_id,
                )

    # --- metric collection ----------------------------------------------------------
    def _maybe_collect(self) -> None:
        """Sample every monitored source that is due, each on its own interval gate. Best-effort:
        a collection error must not touch the job loop or the heartbeat."""
        mon = self.services.config.monitoring
        if not mon.enabled:
            return
        now = time.monotonic()
        for source in self.services.sources:
            if not source.enabled:
                continue
            if now - self._last_collect.get(source.name, 0.0) < source.interval_s:
                continue
            self._last_collect[source.name] = now
            try:
                self._collect(source)
            except Exception as exc:
                # the last good numbers must not stay up looking current
                log.warning("monitoring %s failed: %s", source.name, exc)
                self.services.snapshots[source.name] = SourceSnapshot(data=None, ok=False)

    def _collect(self, source: MonitorSource) -> None:
        """Store one source's samples, alert on its evaluations, publish its snapshot.

        ``data is None`` means the underlying service is unreachable: recorded as ``ok=False``
        so the UI says so, rather than leaving the last good numbers on screen looking live.
        """
        samples, evals, data = source.collect()
        self.services.metrics.record_many(samples)
        self.services.alerts.evaluate(evals, self.services.alert_channels())
        self.services.snapshots[source.name] = SourceSnapshot(data=data, ok=data is not None)

    # --- periodic maintenance -------------------------------------------------------
    def _maybe_maintain(self) -> None:
        cfg = self.services.config
        now = time.monotonic()
        if now - self._last_maintenance < cfg.worker.maintenance_interval_s:
            return
        self._last_maintenance = now
        self._maintain()

    def _maintain(self) -> None:
        """Run every maintenance step. Each is on its own: one that fails is logged and must not
        keep the others, quota alerts among them, from running."""
        for step in (
            self._prune_retention,
            self._revive_dead,
            self._check_quota,  # one ntfy per usage threshold crossed this quota period
            self._check_wan_reconcile,  # yesterday's record against the router's sampled rate
            self._check_updates,  # weekly list of containers with a newer image
            self._schedule_scan,  # weekly library scan
            self._find_numbers,  # episodes TMDb did not have yet
        ):
            try:
                step()
            except Exception as exc:
                log.exception("maintenance step %s failed: %s", step.__name__, exc)

    def _prune_retention(self) -> None:
        """Trim finished jobs + old audit rows (JSONL kept as source of truth) and old metric
        samples (their own retention window)."""
        cfg = self.services.config
        removed = (
            self.services.queue.prune_old(cfg.worker.retention_days)
            + self.services.audit.prune_old(cfg.worker.retention_days)
            + self.services.metrics.prune_old(cfg.monitoring.retention_days)
            + self.services.metrics.compact(cfg.monitoring.raw_days)
            + self.services.alerts.prune_old(cfg.monitoring.retention_days)
            + self.services.notify.prune_old(cfg.worker.retention_days)
        )
        if removed:
            log.info("retention pruned %d old rows", removed)
            self._maybe_vacuum()

    def _revive_dead(self) -> None:
        """Give transient-cause deaths one more spaced-out chance."""
        cfg = self.services.config.worker
        revived = self.services.queue.revive_dead(
            cooldown_s=cfg.dead_revive_cooldown_s, max_revives=cfg.dead_revive_max
        )
        if revived:
            log.info("auto-revived %d dead job(s)", revived)

    def _maybe_vacuum(self) -> None:
        """Give space back once a quarter of the file is unused. Less than that is reused by new
        rows, and rewriting the whole file daily made every backup of it start from scratch."""
        db = self.services.db
        try:
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            if free * 4 < db.execute("PRAGMA page_count").fetchone()[0]:
                return
            db.commit()
            db.execute("VACUUM")
            # VACUUM writes the new file through the WAL, which otherwise stays that large
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception as exc:
            log.warning("vacuum failed: %s", exc)

    def _check_quota(self) -> None:
        """Alert on the household's plan, and on any quota that has an allocation.

        **Measured from the router, not from the ledger.** This used to read
        ``ledger.totals()``, which counts what the pipeline downloaded and nothing else — over one
        real period that read 409.05 GB against 505.36 GB actually consumed, so the alert would
        have reported 81% of a 500 GB plan while the household was already over it. The ledger
        is a record of downloads; the link is what a quota is about.

        Thresholds fire once each per period: the household's high-water mark lives on the period
        row, each quota's in ``quota_alerts``, and only moves once the alert is delivered. A quota
        with no allocation raises nothing — it is tracked, not bounded, and inventing a threshold
        for it would page about a pot whose size nobody has decided.
        """
        cfg = self.services.config
        periods = self.services.quota_periods
        period = periods.latest()
        pcts = sorted(cfg.worker.quota_alert_pcts)
        if period is None or not pcts:
            return
        # divides the start day, so a quota renewed midday does not count the whole of it
        result = self.services.period_usage(period)

        if period.limit_bytes > 0:
            level = self._crossed(result.household, period.limit_bytes, pcts, period.alerted_pct)
            if level is not None and self._send_quota_alert(
                name="Household",
                used=result.household,
                limit=period.limit_bytes,
                since=_since(period),
                event="quota",
            ):
                periods.set_alerted(period.id, level)

        already = periods.alerted_quotas(period.id)
        for quota in result.quotas:
            if quota.allocation <= 0:
                continue
            level = self._crossed(
                quota.used, quota.allocation, pcts, already.get(quota.key, 0)
            )
            if level is None:
                continue
            if self._send_quota_alert(
                name=quota.label,
                used=quota.used,
                limit=quota.allocation,
                since=_since(period),
                event="quota-person",
            ):
                periods.set_quota_alerted(period.id, quota.key, level)

    def _check_wan_reconcile(self, now: _dt.datetime | None = None) -> None:
        """Once a day, hold yesterday's ``wan_usage`` total against the ``metrics`` samples.

        This is the cross-check from pitfall 23, run automatically. Done by hand it found a
        duplicated router row that had fabricated ~720 GB across four device-days — twelve days
        after it started, and against a ``metrics`` table with 30-day retention, so a little later
        and the evidence would have expired. The message names the day's heaviest device because
        that is where a bad row has been every time.
        """
        cfg = self.services.config
        router = cfg.monitoring.router
        if not router.enabled:
            return
        q = self.services.queue
        today = (now or _dt.datetime.now(_dt.UTC)).date()
        day = (today - _dt.timedelta(days=1)).isoformat()
        if q.get_meta(WAN_RECONCILED_KEY) == day:
            return
        q.set_meta(WAN_RECONCILED_KEY, day)

        rx, samples = self.services.metrics.day_sum("wan.rx", day)
        tx, _ = self.services.metrics.day_sum("wan.tx", day)
        recorded = self.services.wan.totals(start=day, end=day)["total"]
        check = reconcile(day, recorded, rx + tx, samples, router.interval_s)
        if check is None:
            log.info("wan: %s not reconciled (too few samples or too little traffic)", day)
            return
        log.info(
            "wan: %s recorded %d B against %d B sampled (ratio %.2f)",
            day, check.recorded, check.sampled, check.ratio,
        )
        if not check.suspect:
            return
        heaviest = fold_identities(
            self.services.wan.by_device(start=day, end=day), self.services.devices()
        )
        top = (
            f" Heaviest device: {heaviest[0].host} ({human_bytes(heaviest[0].total)})."
            if heaviest else ""
        )
        direction = "over" if check.ratio > 1 else "under"
        # ASCII only: ntfy header text is latin-1.
        sent = self.services.notify.send(
            "wan-reconcile",
            title=f"WAN usage for {day} looks {direction}-counted",
            body=(
                f"Recorded {human_bytes(check.recorded)} but the router's own rate samples add up"
                f" to {human_bytes(check.sampled)} (x{check.ratio:.2f}).{top}"
                " Check that device's row for the day on the Internet page."
            ),
            tags=["warning", "bar_chart"],
            priority=PRIORITY_STATUS,
        )
        if not sent and self.services.notify.enabled("wan-reconcile"):
            q.set_meta(WAN_RECONCILED_KEY, "")  # ntfy is down: check again next time

    def _check_updates(self, now: _dt.datetime | None = None) -> None:
        """Once a week, say which containers have an update. Waits for a successful check, and
        only counts as done once delivered, so ntfy being down delays it instead of losing it."""
        cfg = self.services.config.monitoring.updates
        images = self.services.snapshot("updates").rows
        if not self.services.source_enabled("updates") or not images:
            return
        due = last_due(now or _dt.datetime.now(), cfg.weekday, cfg.hour).date().isoformat()
        q = self.services.queue
        if q.get_meta(UPDATES_NOTIFIED_KEY) == due:
            return
        projects = pending(images)
        count = sum(len(names) for names in projects.values())
        if count and self.services.notify.enabled("updates"):
            lines = [f"**{project}**: {', '.join(names)}" for project, names in projects.items()]
            unknown = [i.name for i in images if i.update is None]
            if unknown:
                lines.append(f"Could not check: {', '.join(unknown)}")
            if not self.services.notify.send(
                "updates",
                title=f"{count} update{'s' * (count != 1)} available",
                body="\n\n".join(lines),
                tags=["package"],
                priority=PRIORITY_STATUS,
            ):
                return
        q.set_meta(UPDATES_NOTIFIED_KEY, due)

    def _schedule_scan(self, now: _dt.datetime | None = None) -> None:
        """Once a week, queue a library scan, unless one is already waiting or running."""
        cfg = self.services.config.library
        if not cfg.enabled or cfg.scan_weekday is None:
            return
        due = last_due(now or _dt.datetime.now(), cfg.scan_weekday, cfg.scan_hour)
        q = self.services.queue
        if q.get_meta(LIBRARY_SCAN_KEY) == due.date().isoformat():
            return
        waiting = q.list(statuses=(QUEUED, PROCESSING), limit=1000)
        if not any(job.kind == LIBRARY_SCAN for job in waiting):
            q.enqueue(LIBRARY_SCAN, {"root": None, "full": False}, label="library scan")
        q.set_meta(LIBRARY_SCAN_KEY, due.date().isoformat())

    def _find_numbers(self, now: _dt.datetime | None = None) -> None:
        """Look up again the episodes TMDb could not place when they arrived. One that is there by
        now goes through the pipeline once more, which renames it."""
        numbering, client = self.services.numbering, self.services.arr_client("sonarr")
        if not numbering.on or client is None:
            return
        waiting = numbering.waiting()
        for key, last in numbering.due(now or _dt.datetime.now(_dt.UTC)):
            try:
                file = client.get_episode_file(int(key))  # type: ignore[attr-defined]
                n = numbering.of_file(waiting[key]["series"], file["path"], []) if file else None
            except Exception as exc:
                log.warning("looking up episode %s again: %s", key, type(exc).__name__)
                continue
            if file is None or n is None:  # deleted, or joined with another episode
                numbering.forget(key)
                continue
            instance = self.services.arr_instance("sonarr")
            path = str(to_local(instance, file["path"])) if instance else file["path"]
            if n.answer.use is not None:
                self.services.queue.enqueue(
                    RERUN, rerun_payload("sonarr", path, renumber=True), label=f"re-run {Path(path).name}")
            elif last and n.answer.how == "missing":
                self.services.notify.send(
                    "episode-number",
                    title=f"{n.series['title']} - episode not on TMDb",
                    body=f"- file: {Path(path).name}\n\nTMDb still does not list it after two weeks, so it "
                         "keeps this number. A rule under `shows` in Settings can give it another.",
                    tags=["sonarr", "warning"],
                    priority=PRIORITY_FAILURE,
                    path=path,
                )

    @staticmethod
    def _crossed(used: int, limit: int, pcts: list[int], already: int) -> int | None:
        """The highest threshold this usage crosses, or None if none is newly crossed."""
        if limit <= 0:
            return None
        pct = used / limit * 100
        crossed = [t for t in pcts if pct >= t]
        if not crossed or crossed[-1] <= already:
            return None
        return crossed[-1]

    def _send_quota_alert(
        self, *, name: str, used: int, limit: int, since: str, event: str
    ) -> bool:
        """Whether it was delivered, or is switched off and so has nothing to deliver."""
        if not self.services.notify.enabled(event):
            return True
        pct = round(used / limit * 100) if limit else 0
        over = used > limit
        # ASCII hyphen deliberately: ntfy header text is latin-1, and an em dash arrives as "?".
        return self.services.notify.send(
            event,
            title=f"{name} quota {pct}% used",
            body=(
                f"Since {since}: {human_bytes(used)} of {human_bytes(limit)}"
                f" ({pct}%){' - OVER LIMIT' if over else ''}."
            ),
            tags=["chart_with_upwards_trend", "rotating_light" if over else "warning"],
            priority=PRIORITY_FAILURE if over else PRIORITY_STATUS,
        )


def _since(period) -> str:
    """The date an alert's figures are measured from — the effective start, not the renewal
    moment, so the number and the date it quotes come from the same window. ASCII only: ntfy
    header text is latin-1."""
    return period.effective_start[:10]
