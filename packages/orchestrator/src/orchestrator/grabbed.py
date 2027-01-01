"""Says that Sonarr or Radarr picked a download, with a link to that very title.

Their own notifications can only hold one address, the same for everything they send. This needs "On
Grab" switched on in their webhook, and off in their ntfy connection, or it is said twice.
"""

from __future__ import annotations

import logging
from typing import Any

from mediacore.arr.events import parse_event
from mediacore.notify import PRIORITY_STATUS

from orchestrator.hub import queue_title
from orchestrator.links import ids_of, links
from orchestrator.services import Services
from orchestrator.util import human_bytes

log = logging.getLogger(__name__)


def say_grabbed(services: Services, app: str, payload: dict[str, Any]) -> None:
    """Runs after the webhook was answered, so nothing here may hold that up or fail it."""
    try:
        event, release = parse_event(app, payload), payload.get("release") or {}
        item = (services.hub.title(app, event.item_id) if event.item_id else None) or payload.get(
            "movie" if app == "radarr" else "series") or {}
        home = next((a.url for a in services.config.apps if a.name.lower() == app), None)
        facts = [release.get("quality"), human_bytes(release["size"]) if release.get("size") else None,
                 f"from {release['indexer']}" if release.get("indexer") else None]
        services.notify.send(
            "grabbed", title=f"{_name(services, app, item, payload) or event.label} - download found",
            body="\n\n".join(filter(None, [", ".join(f for f in facts if f), release.get("releaseTitle")])),
            tags=[app, "inbox_tray"], priority=PRIORITY_STATUS,
            click=links(app, ids_of(item), home)[0][1] if home else None,
        )
    except Exception:
        log.exception("could not say what %s grabbed", app)


def _name(services: Services, app: str, item: dict[str, Any], payload: dict[str, Any]) -> str:
    """As in the list of downloads: with TMDb's numbers, and a whole season as one."""
    if app == "radarr":
        return queue_title(app, [{"movie": item}])
    rows = [{"series": item, "seriesId": item.get("id"), "seasonNumber": e.get("seasonNumber"), "episode": e}
            for e in payload.get("episodes") or []]
    services.numbering.put_on(rows)
    return queue_title(app, rows) if rows else ""
