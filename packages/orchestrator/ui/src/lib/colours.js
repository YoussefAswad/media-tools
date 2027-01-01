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

/** Any colour the page knows, such as oklch(), as #rrggbb. */
function hex(colour) {
  const one = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  one.fillStyle = colour;
  one.fillRect(0, 0, 1, 1);
  return "#" + [...one.getImageData(0, 0, 1, 1).data].slice(0, 3).map((n) => n.toString(16).padStart(2, "0")).join("");
}

export function paint(id = colour()) {
  document.documentElement.dataset.colour = id;
  // the bar of the browser around the app, and that of the phone: Firefox takes the latter from the
  // manifest, which it reads at every start and uses from the next one on
  const bg = hex(getComputedStyle(document.body).backgroundColor);
  const manifest = document.querySelector('link[rel="manifest"]');
  const href = `/manifest.json?bar=${bg.slice(1)}&colour=${id}`;
  if (manifest && manifest.getAttribute("href") !== href) manifest.setAttribute("href", href);
  for (const l of document.querySelectorAll('link[rel$="icon"]')) l.href = `/static/icons/${id}-192.png`;
  for (const m of document.querySelectorAll('meta[name="theme-color"]')) if (matchMedia(m.media).matches) m.content = bg;
}
