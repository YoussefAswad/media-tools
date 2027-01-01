// The polling layer: every live panel on every page.
//
// A panel is any element with data-src. See the attribute table in the orchestrator README —
// this file is the only implementation of that contract.
//
// Exposes window.Panels for the page-specific scripts that load after it:
//   Panels.state        the shared filter state (q, app, page, range, start, end, units)
//   Panels.refresh(el)  re-fetch one panel now
//   Panels.refreshAll() re-fetch every panel now
//
// No external libraries, by design: the CSP forbids them and the whole UI is server-rendered.
(function () {
  // The server shows and reads times in this zone (web/localtime.py). Set before the first fetch.
  try {
    var _tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (_tz) {
      document.cookie = "tz=" + encodeURIComponent(_tz) + ";path=/;max-age=31536000;samesite=lax";
    }
  } catch (e) { /* the server falls back to UTC, and its forms say so */ }

  var searchEl = document.getElementById("search");
  // default range comes from the server-marked active chip (e.g. "period" when one exists)
  var _rf = document.getElementById("range-filter");
  var _active = _rf && _rf.querySelector(".chip.active");
  // display-unit preference (GB vs GiB) is remembered per browser
  var _units = "";
  try { _units = localStorage.getItem("dl-units") || ""; } catch (e) { /* ignore */ }
  var state = {
    q: "", app: "", page: 1,
    range: (_active && _active.dataset.range) || "30d",
    start: "", end: "",
    units: _units,
  };
  // reflect the remembered unit choice on the toggle before the first fetch
  var _uf = document.getElementById("unit-filter");
  // with nothing remembered, the server marks the unit the plan is written in
  if (_uf && state.units) {
    _uf.querySelectorAll(".chip").forEach(function (c) {
      c.classList.toggle("active", (c.dataset.units || "") === state.units);
    });
  }

  function buildUrl(el) {
    var base = el.dataset.src;
    var params = new URLSearchParams();
    if (el.hasAttribute("data-searchable") && state.q) params.set("q", state.q);
    if (state.app) params.set("app", state.app);
    if (el.hasAttribute("data-ranged")) {
      if (state.start || state.end) {
        if (state.start) params.set("start", state.start);
        if (state.end) params.set("end", state.end);
      } else {
        params.set("range", state.range);
      }
    }
    if (el.hasAttribute("data-unit-aware") && state.units) params.set("units", state.units);
    // Generic chip groups: every non-empty data-* on the active chip becomes a query param, so a
    // new filter dimension needs only a `.filters` group and a data-<name> on its chips. This
    // replaced two hardcoded variants (data-filtered read result+type, data-source-filtered read
    // source) that between them did nothing this doesn't.
    var groups = el.dataset.chipFilters;
    if (groups) {
      groups.split(",").forEach(function (id) {
        var box = document.getElementById(id.trim());
        if (box && box.tagName === "SELECT") {
          if (box.value) params.set(box.name, box.value);
          return;
        }
        var active = box && box.querySelector(".chip.active");
        if (!active) return;
        Object.keys(active.dataset).forEach(function (k) {
          if (active.dataset[k]) params.set(k, active.dataset[k]);
        });
      });
    }
    if (el.hasAttribute("data-paged") && state.page > 1) params.set("page", state.page);
    var qs = params.toString();
    return qs ? base + (base.indexOf("?") < 0 ? "?" : "&") + qs : base;
  }

  // heights.js holds a panel at its last height until data-ready; fill that space with rows
  function fill(el) {
    var row = el.querySelector("[data-skel] .skel-row:last-child");
    var h = window.PanelHeights.known[el.dataset.src] || 0;
    for (var i = 0; row && i < 20 && row.parentNode.offsetHeight < h; i += 1) {
      row.parentNode.appendChild(row.cloneNode(true));
    }
  }

  function ready(el) {
    if (el.hasAttribute("data-ready")) return;
    el.setAttribute("data-ready", "");
    window.PanelHeights.remember(el);  // the first answer only: later ones may be filtered or opened
  }

  // grey shapes promise an answer, so they must not stay up when there is none
  function failed(el, seq) {
    if (seq !== el._seq || el.hasAttribute("data-ready")) return;
    var skel = el.querySelector("[data-skel]");
    if (!skel) return;
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Could not load this. Refresh the page to try again.";
    skel.replaceWith(p);
  }

  function refresh(el) {
    // a slow reply must not overwrite the answer to a later question
    var seq = el._seq = (el._seq || 0) + 1;
    fetch(buildUrl(el), { headers: { "X-Requested-With": "poll" } })
      .then(function (r) {
        if (r.status === 401) { location.reload(); return null; }  // signed out: to the login page
        return r.ok ? r.text() : null;
      })
      .then(function (html) {
        if (html === null) { failed(el, seq); return; }
        if (seq !== el._seq || html === el._lastHtml) return;  // unchanged: don't touch the DOM
        // sections the reader opened stay open, matched by data-key
        var open = Array.prototype.map.call(
          el.querySelectorAll("details[data-key][open]"), function (d) { return d.dataset.key; });
        el.innerHTML = html;
        if (open.length) el.querySelectorAll("details[data-key]").forEach(function (d) {
          if (open.indexOf(d.dataset.key) >= 0) d.open = true;
        });
        el._lastHtml = html;
        ready(el);
        if (el._onSwap) el._onSwap();  // let a panel re-apply state the swap just wiped
      })
      .catch(function () { failed(el, seq); });
  }

  // a chip is a toggle, so say so for anything not reading the colour
  document.querySelectorAll(".filters .chip").forEach(function (c) {
    c.setAttribute("aria-pressed", String(c.classList.contains("active")));
  });

  var panels = Array.prototype.slice.call(document.querySelectorAll("[data-src]"));
  function refreshAll() { panels.forEach(refresh); }

  // a timed refresh must not pull a field out from under someone filling it in
  function inUse(el) {
    var a = document.activeElement;
    return el.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName);
  }

  // nothing polls while the page is in the background, so catch up when it comes back
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) return;
    panels.forEach(function (el) {
      if (el.dataset.interval !== "0" && !inUse(el)) refresh(el);
    });
  });

  panels.forEach(fill);
  panels.forEach(function (el) {
    refresh(el);
    var interval = parseInt(el.dataset.interval || "3000", 10);
    if (interval > 0) {
      setInterval(function () {
        if (!document.hidden && !inUse(el)) refresh(el);
      }, interval);
    }
  });

  // any panel with data-paged pages through its own [data-page] children
  panels.forEach(function (el) {
    if (!el.hasAttribute("data-paged")) return;
    el.addEventListener("click", function (e) {
      var pager = e.target.closest("[data-page]");
      if (pager && !pager.disabled) {
        state.page = parseInt(pager.dataset.page, 10) || 1;
        refresh(el);
        // the next page starts at its top, not where the button was
        (el.closest(".card") || el).scrollIntoView({ block: "start" });
      }
    });
  });

  // a <select> named in data-chip-filters is a filter group too
  document.querySelectorAll("[data-chip-filters]").forEach(function (el) {
    el.dataset.chipFilters.split(",").forEach(function (id) {
      var box = document.getElementById(id.trim());
      if (box && box.tagName === "SELECT") box.addEventListener("change", function () {
        state.page = 1;
        refreshAll();
      });
    });
  });

  if (searchEl) {
    var t;
    searchEl.addEventListener("input", function () {
      clearTimeout(t);
      t = setTimeout(function () {
        state.q = searchEl.value.trim();
        state.page = 1;  // a new query starts at the first page
        refreshAll();
      }, 250);
    });
  }

  // custom date range: date inputs override the preset range chips
  var fromEl = document.getElementById("date-from");
  var toEl = document.getElementById("date-to");
  var clearEl = document.getElementById("date-clear");
  function applyDates() {
    state.start = fromEl ? fromEl.value : "";
    state.end = toEl ? toEl.value : "";
    state.page = 1;
    if (state.start || state.end) {
      var rf = document.getElementById("range-filter");
      if (rf) rf.querySelectorAll(".chip").forEach(function (c) { c.classList.remove("active"); });
    }
    refreshAll();
  }
  if (fromEl) fromEl.addEventListener("change", applyDates);
  if (toEl) toEl.addEventListener("change", applyDates);
  if (clearEl) clearEl.addEventListener("click", function () {
    if (fromEl) fromEl.value = "";
    if (toEl) toEl.value = "";
    state.start = ""; state.end = "";
    var rf = document.getElementById("range-filter");
    var def = _active;  // back to where the page started
    if (rf) rf.querySelectorAll(".chip").forEach(function (c) { c.classList.remove("active"); });
    if (def) def.classList.add("active");
    state.range = (def && def.dataset.range) || "30d";
    state.page = 1;
    refreshAll();
  });

  // chip filter groups (app filter is global; result filter is per-panel)
  document.querySelectorAll(".filters").forEach(function (group) {
    group.addEventListener("click", function (e) {
      var btn = e.target.closest(".chip");
      if (!btn) return;
      e.preventDefault();
      group.querySelectorAll(".chip").forEach(function (c) {
        c.classList.remove("active");
        c.setAttribute("aria-pressed", "false");
      });
      btn.classList.add("active");
      btn.setAttribute("aria-pressed", "true");
      state.page = 1;  // a changed filter invalidates the current page number
      if (group.id === "app-filter") state.app = btn.dataset.app || "";
      if (group.id === "unit-filter") {
        state.units = btn.dataset.units || "";
        try { localStorage.setItem("dl-units", state.units); } catch (e) { /* ignore */ }
      }
      if (group.id === "range-filter") {
        state.range = btn.dataset.range || "30d";
        state.start = ""; state.end = "";  // preset overrides a custom range
        if (fromEl) fromEl.value = "";
        if (toEl) toEl.value = "";
      }
      refreshAll();
    });
  });

  window.Panels = {
    state: state,
    refresh: refresh,
    refreshAll: refreshAll,
  };
})();
