// The colours to choose from, remembered per device. Each is a hue in app.css under [data-colour].
export const COLOURS = [
  ["purple", "Purple"], ["blue", "Blue"], ["graphite", "Graphite"], ["black", "Black"],
  ["teal", "Teal"], ["green", "Green"], ["rose", "Rose"], ["sand", "Sand"],
];
const KEY = "chosen-colour";

export function colour() {
  let id;
  try { id = localStorage.getItem(KEY); } catch { /* the first one, then */ }
  return COLOURS.some(([c]) => c === id) ? id : COLOURS[0][0];
}

export function choose(id) {
  try { localStorage.setItem(KEY, id); } catch { /* until the next visit */ }
  paint(id);
}

export function paint(id = colour()) {
  document.documentElement.dataset.colour = id;
  // the bar of the browser around the app
  const bg = getComputedStyle(document.body).backgroundColor;
  for (const m of document.querySelectorAll('meta[name="theme-color"]')) if (matchMedia(m.media).matches) m.content = bg;
}
