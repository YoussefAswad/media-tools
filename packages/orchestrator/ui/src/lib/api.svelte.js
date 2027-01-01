// Talking to the server: panels that keep themselves current, and actions.
const HEADERS = { Accept: "application/json", "X-Requested-With": "poll" };
const KEPT = "next:";

/** Whether the last question got an answer. */
export const net = $state({ ok: true });
/** A short message at the bottom of the screen. */
export const note = $state({ text: "", bad: false });

let hide;
export function say(text, bad = false) {
  clearTimeout(hide);
  note.text = text;
  note.bad = bad;
  hide = setTimeout(() => (note.text = ""), bad ? 7000 : 2500);
}

function signIn() {
  for (const k of Object.keys(localStorage)) if (k.startsWith(KEPT)) localStorage.removeItem(k);
  location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
}

export async function read(url) {
  let r;
  try {
    r = await fetch(url, { headers: HEADERS });
  } catch (e) {
    net.ok = false;
    throw e;
  }
  net.ok = r.status < 502;
  if (r.status === 401) signIn();
  if (!r.ok) throw new Error(String(r.status));
  return r.text();
}

/** Post to one of the ordinary routes. They answer with a redirect, which is a yes. */
export async function act(url) {
  let r;
  try {
    r = await fetch(url, { method: "POST", headers: HEADERS, redirect: "manual" });
  } catch {
    say("No answer from the server. Check how things stand, then try again.", true);
    return false;
  }
  if (r.type === "opaqueredirect" || r.ok) return true;
  if (r.status === 401) signIn();
  const doc = new DOMParser().parseFromString(await r.text(), "text/html");
  say(doc.querySelector(".card.alert p")?.textContent.trim() || "That did not work.", true);
  return false;
}

/** One panel's data. Shows what was last known at once, then asks. */
export class Panel {
  data = $state.raw(null);
  failed = $state(false);
  #text = "";
  #seq = 0;

  constructor(url, seconds) {
    this.url = url;
    this.seconds = seconds;
    try {
      const kept = localStorage.getItem(KEPT + url);
      if (kept) { this.data = JSON.parse(kept); this.#text = kept; }
    } catch { /* start empty */ }
  }

  async load() {
    this.asked = true;
    const seq = ++this.#seq;
    const url = this.url;
    try {
      const text = await read(url);
      if (seq !== this.#seq) return; // a later question has been asked
      this.failed = false;
      if (text === this.#text) return;
      this.#text = text;
      this.data = JSON.parse(text);
      // only the plain panels: a search is not worth keeping
      if (!url.includes("?")) try { localStorage.setItem(KEPT + url, text); } catch { /* full */ }
    } catch {
      if (seq === this.#seq) this.failed = true;
    }
  }

  async ask(url) {
    this.url = url;
    await this.load();
  }
}

/** Keep panels current while their page is the one being looked at. Use inside $effect. The other
    pages ask once, when there is time, so that there is nothing left to draw when they slide in. */
export function keep(panels, on) {
  if (!on) {
    const soon = setTimeout(() => panels.forEach((p) => p.asked || p.load()), 900);
    return () => clearTimeout(soon);
  }
  panels.forEach((p) => p.load());
  const timers = panels.map((p) => setInterval(() => document.hidden || p.load(), p.seconds * 1000));
  const back = () => document.hidden || panels.forEach((p) => p.load());
  document.addEventListener("visibilitychange", back);
  return () => {
    timers.forEach(clearInterval);
    document.removeEventListener("visibilitychange", back);
  };
}
