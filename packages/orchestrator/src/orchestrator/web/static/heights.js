// Holds each panel at the height it had last time until its first answer, so pages do not jump.
//
// Loaded in the <head> on purpose: it has to be in force before the first paint, when the panels do
// not exist yet, so it writes style rules rather than touching elements. poll.js ends the hold by
// setting data-ready, and records the height for next time. Kept per page and screen width.
(function () {
  var STORE = "panel-heights";
  var page = location.pathname + " " + window.innerWidth;
  var all = {};
  try { all = JSON.parse(localStorage.getItem(STORE)) || {}; } catch (e) { /* start empty */ }
  var known = all[page] || {};
  var css = Object.keys(known).map(function (src) {
    return "[data-src=" + JSON.stringify(src) + "]:not([data-ready]){height:" + Number(known[src]) +
      "px;overflow:hidden}";
  }).join("\n");
  if (css) {
    var style = document.createElement("style");
    style.textContent = css;
    document.head.appendChild(style);
  }

  window.PanelHeights = {
    known: known,
    remember: function (el) {
      // a job's own page arrives complete, and there is one per job: nothing to hold or collect
      if (el.offsetParent === null || /\d/.test(location.pathname)) return;
      el.style.display = "flow-root";  // count the margins inside it, as the held height will
      known[el.dataset.src] = el.offsetHeight;
      el.style.display = "";
      all[page] = known;
      try { localStorage.setItem(STORE, JSON.stringify(all)); } catch (e) { /* ignore */ }
    },
  };
})();
