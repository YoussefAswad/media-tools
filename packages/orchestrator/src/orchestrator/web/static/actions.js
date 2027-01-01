// Buttons that act in place: the form is sent in the background and the panels fetch again, so the
// page keeps its position, its filters and its open sections.
//
// Covers every form inside a panel, and any other form marked data-stay. Without this script the
// same forms work as plain ones. A form that leads to another page still goes there.
//
// Loaded after poll.js, which it reaches through window.Panels.
(function () {
  var note = document.getElementById("note");
  var hide;

  function say(text, bad) {
    clearTimeout(hide);
    note.textContent = text;
    note.className = bad ? "note-bar bad" : "note-bar";
    hide = setTimeout(function () { note.textContent = ""; }, bad ? 8000 : 2500);
  }

  // what went wrong, in the server's words: its own error card, or the detail of a refusal
  function reason(body) {
    try { return String(JSON.parse(body).detail); } catch (e) { /* a page, not JSON */ }
    var doc = new DOMParser().parseFromString(body, "text/html");
    var text = doc.querySelector(".card.alert p") || doc.querySelector(".card.alert[role=alert]");
    return text ? text.textContent.trim() : "That did not work.";
  }

  function done(form) {
    if (form.classList.contains("stack")) {  // a filled-in form, not a single button
      var fold = form.closest("details");
      if (fold) fold.open = false;
      if (form.hasAttribute("data-stay")) form.reset();
      say("Saved");
    }
    window.Panels.refreshAll();
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    // a declined confirm() has already cancelled it
    if (e.defaultPrevented || !form.matches("[data-src] form, form[data-stay]")) return;
    e.preventDefault();
    if (form.hasAttribute("aria-busy")) return;
    var body = new URLSearchParams(new FormData(form));
    form.setAttribute("aria-busy", "true");
    fetch(form.action, { method: "POST", body: body })
      .then(function (r) {
        var at = new URL(r.url);
        if (!r.ok || at.searchParams.has("error")) {
          return r.text().then(function (t) { say(reason(t), true); });
        }
        if (at.pathname !== location.pathname) { location.assign(r.url); return; }
        done(form);
      })
      .catch(function () { say("No answer from the server. Check how things stand, then try again.", true); })
      .then(function () { form.removeAttribute("aria-busy"); });
  });
})();
