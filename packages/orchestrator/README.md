# orchestrator

The product: a FastAPI webhook service, a durable SQLite job queue + worker, a per-file dispatch
pipeline, a back-catalogue library index, a bandwidth ledger, per-device household WAN usage,
host/container/SMART monitoring with a debouncing alert engine, ntfy status, and a
server-rendered web UI.

Composes `mkvprune` (as a subprocess) and `mediacore` (as a library).

## Layout

```
core            queue, ledger, wan_usage, devices, quota, metrics, alerts, services, runner, titles
steps/          the per-file pipeline, one class per step   (see CLAUDE.md)
library/        index / estimate / scan / queued            — the Clean-up page's data
quota.py        WAN usage -> per-person quotas (pure)       — the Quota tab's arithmetic
monitor/        disk / docker / system / smart / wan        — one class per monitored source
web/
  deps.py       template env, services accessor, UI auth, page()/partial()
  presenters.py domain objects -> template shapes (tones, human strings, row dicts)
  routes/       one router per tab
  templates/    Jinja2, server-rendered
  static/       poll.js, actions.js, library.js, yaml.js, app.css
```

## The UI is server-rendered HTML over a polling layer

No client framework and no vendored libraries — the CSP forbids external scripts, and every
view is a Jinja partial the server already knows how to render. `poll.js` re-fetches each
panel on its own interval and swaps its `innerHTML`, preserving scroll position.

**A panel is any element with `data-src`.** These attributes are the whole contract:

| attribute | on | effect |
|---|---|---|
| `data-src` | panel | partial URL to fetch (**required**) |
| `data-interval` | panel | poll milliseconds; `0` = fetch once, refresh only on demand |
| `data-searchable` | panel | append `q` from the `#search` box |
| `data-ranged` | panel | append `range`, or `start`/`end` from the date inputs |
| `data-unit-aware` | panel | append `units` (`si` or `iec`, remembered per browser; absent = the plan's own unit) |
| `data-paged` | panel | append `page`; `[data-page]` children inside the panel set it |
| `data-chip-filters` | panel | comma-separated ids of `.filters` groups (every non-empty `data-*` on the active chip becomes a query param) or of `<select>`s (`name` and value) |
| `data-key` | a `<details>` in a panel | keeps it open across a swap |

Adding a filter dimension therefore needs no JavaScript: add a `.filters` group with an id, give
its chips `data-<name>="<value>"`, and name the group in the panel's `data-chip-filters`. The
route receives `<name>` as a query parameter.

Things worth knowing:

- **A form inside a panel acts in place** (`actions.js`): it is sent in the background and every panel
  fetches again. Add `data-stay` for the same outside a panel. The route stays an ordinary
  POST-redirect-GET; a redirect to another page is followed, and an error card becomes a short message.

- **Timed refreshes stop while the page is hidden**, and skip a panel whose form field has focus.

- **The Library list has `data-interval="0"` on purpose.** It must not move under someone picking
  files, so `library.js` refreshes it only while nothing is picked or open.
- **A panel starts as a skeleton** (`skel()` in `_skel.html`) and holds the height it had last time
  (`heights.js`, in `localStorage` per page and screen width) until its first answer, so pages do not jump.
- **A panel's `_onSwap` hook** lets a page-specific script re-apply state the innerHTML swap
  wiped (`library.js` uses it to restore checkboxes after paging).
