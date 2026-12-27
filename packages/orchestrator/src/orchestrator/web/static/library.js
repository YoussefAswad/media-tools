// Library tab: a selection that survives paging, filtering and re-renders, and the
// confirmation that quotes what queueing it would actually do.
//
// Loaded after poll.js, which it reaches through window.Panels.
(function () {
  var state = window.Panels.state;

  // Decimal (base-1000) formatting, matching the server's `human_bytes` so the number in the
  // confirmation reads the same as the one in the table it came from.
  function fmtBytes(n) {
    n = Math.abs(n || 0);
    var units = ["B", "KB", "MB", "GB", "TB", "PB"], i = 0;
    while (n >= 1000 && i < units.length - 1) { n /= 1000; i += 1; }
    return i === 0 ? Math.round(n) + " B" : n.toFixed(2) + " " + units[i];
  }

  // "+840 MB" / "−1.20 GB" / "" when there is nothing to say. `unknown` counts files that don't
  // report every track's size, so the figure is a floor — say so rather than quoting it flat.
  function deltaPhrase(delta, unknown) {
    if (!delta) return unknown ? "The size change is not known for " + unknown + " of them." : "";
    var s = "Estimated size change: " + (delta < 0 ? "\u2212" : "+") + fmtBytes(delta);
    s += delta < 0 ? " reclaimed." : " added.";
    if (unknown) s += " " + unknown + " of them are only partly counted, so it could be more.";
    return s;
  }

  var libPanel = document.getElementById("library-panel");
  if (libPanel) {
    var libForm = document.getElementById("library-form");
    var bar = document.getElementById("lib-bar");
    var queueBtn = document.getElementById("lib-queue");
    var clearBtn = document.getElementById("lib-clear");
    // path -> {delta, known}: the delta travels with the selection so a pick spanning several
    // pages can still be totalled without asking the server again.
    //
    // Persisted for the tab's session: curating 200 files is real work, and losing it to a
    // stray reload or a click through to a job was a genuinely annoying way to lose it. Scoped
    // to sessionStorage, not localStorage — a selection is about this sitting, not forever.
    var STORE = "lib-selection";
    var selected = new Map();
    try {
      var saved = JSON.parse(sessionStorage.getItem(STORE) || "[]");
      if (Array.isArray(saved)) saved.forEach(function (e) { selected.set(e[0], e[1]); });
    } catch (e) { /* private mode, cleared storage, older shape — start empty */ }

    var persist = function () {
      try {
        sessionStorage.setItem(STORE, JSON.stringify(Array.from(selected.entries())));
      } catch (e) { /* storage full or blocked: the selection still works in memory */ }
    };

    var syncSelection = function () {
      var n = selected.size;
      bar.hidden = n === 0;
      queueBtn.textContent = "Clean up " + n + (n === 1 ? " file" : " files");
      var boxes = libPanel.querySelectorAll("input.libsel");
      var wholePage = boxes.length > 0;
      boxes.forEach(function (b) {
        b.checked = selected.has(b.value);
        if (!b.checked) wholePage = false;
      });
      var head = document.getElementById("lib-check-page");
      if (head) head.checked = wholePage;
      persist();
    };
    libPanel._onSwap = syncSelection;

    var remember = function (box) {
      selected.set(box.value, {
        delta: parseInt(box.dataset.delta, 10) || 0,
        known: box.dataset.known !== "0",
      });
    };

    libPanel.addEventListener("change", function (e) {
      var box = e.target;
      if (box.id === "lib-check-page") {
        libPanel.querySelectorAll("input.libsel").forEach(function (b) {
          if (box.checked) remember(b); else selected.delete(b.value);
        });
      } else if (box.classList && box.classList.contains("libsel")) {
        if (box.checked) remember(box); else selected.delete(box.value);
      } else {
        return;
      }
      syncSelection();
    });

    // a scan can finish while the page is open; never move the list under someone picking from it
    setInterval(function () {
      if (!document.hidden && !selected.size && !libPanel.querySelector("details[open]")) {
        window.Panels.refresh(libPanel);
      }
    }, 60000);

    clearBtn.addEventListener("click", function () { selected.clear(); syncSelection(); });

    // "Clean up all" is a submit button: it only raises the flag and lets the normal submit run,
    // because form.submit() would skip the submit handler that writes the filters. It arrives
    // with the panel, so the click is caught here rather than on the button.
    libPanel.addEventListener("click", function (e) {
      if (e.target.closest("#lib-all")) document.getElementById("lib-flag-all").value = "1";
    });

    // Queueing rewrites every selected file in place and can run for hours — the one action in
    // the app expensive enough to be worth a confirmation, and the only one that had none.
    // Filter-set totals come off the rendered wrapper so "select all matching" can quote the
    // same numbers the table does.
    function confirmQueue(all) {
      var box = libPanel.querySelector(".lib-rows");
      var cap = box ? parseInt(box.dataset.cap, 10) || 0 : 0;
      var n, delta = 0, unknown = 0;
      if (all) {
        n = box ? parseInt(box.dataset.matchingCount, 10) || 0 : 0;
        delta = box ? parseInt(box.dataset.matchingDelta, 10) || 0 : 0;
        unknown = box ? parseInt(box.dataset.matchingUnknown, 10) || 0 : 0;
      } else {
        n = selected.size;
        selected.forEach(function (v) {
          delta += v.delta;
          if (!v.known) unknown += 1;
        });
      }
      if (!n) return false;
      var lines = [
        "Clean up " + (all ? "all " : "") + n + (n === 1 ? " file?" : " files?"),
      ];
      if (cap && n > cap) lines.push("Only the first " + cap + " go in one time.");
      var d = deltaPhrase(delta, unknown);
      if (d) lines.push(d);
      lines.push("Each file is rewritten in place. This can take hours, and new downloads wait their turn.");
      return window.confirm(lines.join("\n\n"));
    }

    // The row checkboxes are UI only (no name attribute), so nothing posts unless it is written
    // here — otherwise the visible page would be the only thing submitted.
    libForm.addEventListener("submit", function (e) {
      var allFlag = document.getElementById("lib-flag-all");
      var all = !!allFlag.value;
      if (!confirmQueue(all)) {
        allFlag.value = "";  // a cancelled "select all" must not arm the next ordinary submit
        e.preventDefault();
        return;
      }
      document.getElementById("lib-flag-q").value = state.q;
      document.getElementById("lib-flag-app").value = state.app;
      document.getElementById("lib-flag-status").value = document.getElementById("lib-status").value;
      document.getElementById("lib-flag-reason").value = document.getElementById("lib-reason").value;
      // whatever is submitted has left the tab: don't carry it into the next visit
      try { sessionStorage.removeItem(STORE); } catch (e) { /* ignore */ }
      if (all) return;
      selected.forEach(function (_v, path) {
        var input = document.createElement("input");
        input.type = "hidden";
        input.name = "paths";
        input.value = path;
        libForm.appendChild(input);
      });
    });
  }
})();
