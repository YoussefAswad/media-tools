// The calendar on the Coming up page: choosing a day, and moving between weeks.
// The server sends every day's list with the week, so choosing a day asks for nothing.
(function () {
  var panel = document.getElementById("calendar");
  var chosen = null;

  function show() {
    var grid = panel.querySelector(".cal");
    if (!grid) return;
    if (!chosen || !grid.querySelector('[data-day="' + chosen + '"]')) chosen = grid.dataset.chosen;
    grid.querySelectorAll("[data-day]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.day === chosen));
    });
    panel.querySelectorAll("[data-list]").forEach(function (l) {
      l.hidden = l.dataset.list !== chosen;
    });
  }

  panel._onSwap = show;  // poll.js calls it after every swap
  panel.addEventListener("click", function (e) {
    var day = e.target.closest("[data-day]");
    var week = e.target.closest("[data-week]");
    if (day) { chosen = day.dataset.day; show(); }
    if (week && !week.disabled) {
      chosen = null;
      panel.dataset.src = "/ui/calendar" + (week.dataset.week ? "?week=" + week.dataset.week : "");
      window.Panels.refresh(panel);
      show();  // already on this week: the answer is the same and nothing is swapped
    }
  });
})();
