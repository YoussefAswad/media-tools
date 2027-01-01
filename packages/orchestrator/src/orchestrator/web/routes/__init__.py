"""One router per tab, mounted by :mod:`orchestrator.app`.

Split out of a single 1 000-line ``app.py`` that held 48 routes plus the presentation helpers.
Every ``/ui/*`` route renders a partial for a polling panel; every mutation posts and redirects.
Auth is declared once per router rather than on each route.
"""

from orchestrator.web.routes import (
    config,
    dashboard,
    downloads,
    health,
    hub,
    internet,
    jobs,
    library,
    login,
    monitoring,
    next_ui,
    people,
    webhooks,
)

#: mounted in this order; paths are absolute so the order is cosmetic.
ROUTERS = [
    health.router,
    webhooks.router,
    login.router,
    dashboard.router,
    jobs.router,
    hub.router,
    library.router,
    downloads.router,
    internet.router,
    people.router,
    monitoring.router,
    config.router,
    next_ui.router,
]

__all__ = ["ROUTERS"]
