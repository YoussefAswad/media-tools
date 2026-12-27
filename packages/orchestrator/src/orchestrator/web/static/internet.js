// Internet tab: read a bar by pointing at it, and open the renewal form from the warning.
(function () {
  function readout(e) {
    var bar = e.target.closest && e.target.closest("[data-read]");
    if (!bar) return;
    var out = bar.closest(".card").querySelector("[data-readout]");
    if (out) out.textContent = bar.dataset.read;
  }
  document.addEventListener("pointerover", readout);
  document.addEventListener("click", readout);

  // A link to a section (/internet#who, #renewed-earlier) arrives before the panels have
  // loaded and pushed it down, so settle on it again after each first load, unless the reader
  // has already started scrolling.
  var settling = location.hash.length > 1;
  ["wheel", "touchstart", "keydown"].forEach(function (name) {
    window.addEventListener(name, function () { settling = false; }, { once: true, passive: true });
  });
  document.querySelectorAll("[data-src]").forEach(function (panel) {
    panel._onSwap = function () {
      panel._onSwap = null;
      var target = settling && document.getElementById(location.hash.slice(1));
      if (!target) return;
      if (target.tagName === "DETAILS") target.open = true;
      target.scrollIntoView({ block: "start" });
    };
  });

  document.addEventListener("click", function (e) {
    var link = e.target.closest("[data-open]");
    var form = link && document.getElementById(link.dataset.open);
    if (!form) return;
    e.preventDefault();
    form.open = true;
    form.scrollIntoView({ block: "center" });
    var first = form.querySelector("input");
    if (first) first.focus({ preventScroll: true });
  });
})();
