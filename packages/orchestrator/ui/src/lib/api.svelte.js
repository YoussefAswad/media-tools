// Talking to the server: panels that keep themselves current, and actions.
const HEADERS = { Accept: "application/json", "X-Requested-With": "poll" };
const KEPT = "next:";

// what each address last answered, so a page that was just left is there again at once
const memory = new Map();
let quiet = 0;
/** Something is sliding for this long. Answers wait for it: nothing is drawn in the middle of a move. */
export const moving = (time) => { quiet = Math.max(quiet, performance.now() + time); };
async function still() {
  for (let left; (left = quiet - performance.now()) > 0; ) await new Promise((r) => setTimeout(r, left));
}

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

/** Nothing of what was shown stays on the device. */
export function forget() {
  memory.clear();
  for (const k of Object.keys(localStorage)) if (k.startsWith(KEPT)) localStorage.removeItem(k);
}

function signIn() {
  forget();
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
  const text = await r.text();
  await still();
  return text;
}

/** Post a form, and hand back the answer, or nothing when there was none. */
export async function send(url, form) {
  const body = form && new URLSearchParams(Object.entries(form).flatMap(([k, v]) => (Array.isArray(v) ? v.map((x) => [k, x]) : [[k, v ?? ""]])));
  try {
    const r = await fetch(url, { method: "POST", headers: HEADERS, redirect: "manual", body });
    if (r.status === 401) signIn();
    return r;
  } catch {
    say("No answer from the server. Check how things stand, then try again.", true);
    return null;
  }
}

/** Post to one of the ordinary routes. They answer with a redirect, which is a yes. */
export async function act(url, form) {
  const r = await send(url, form);
  if (!r) return false;
  if (r.type === "opaqueredirect" || r.ok) return true;
  const text = await r.text();
  let why;
  if (r.headers.get("content-type")?.includes("json")) { const d = JSON.parse(text); why = d.detail ?? d.text; }
  else why = new DOMParser().parseFromString(text, "text/html").querySelector(".card.alert p")?.textContent.trim();
  say(typeof why === "string" && why ? why : "That did not work.", true);
  return false;
}

/** For a list of choices that is saved at once: what was there comes back when it was not taken. */
export async function choose(e, was, run) {
  const box = e.target;
  box.disabled = true;
  const ok = await run(box.value);
  box.disabled = false;
  if (!ok) box.value = was ?? "";
}

/** GB or GiB, for every size in the app. A cookie, because the server writes some of them itself. */
export function useUnits(iec) {
  document.cookie = `units=${iec ? "iec" : "si"}; path=/; max-age=31536000; samesite=lax`;
  memory.clear();
  return Promise.all([...live].map((again) => again()));
}

/** One panel's data. Shows what was last known at once, then asks. */
export class Panel {
  data = $state.raw(null);
  failed = $state(false);
  at = $state(""); // when it was last read, as a clock shows it
  #text = "";
  #seq = 0;

  constructor(url, seconds) {
    this.url = url;
    this.seconds = seconds;
    try {
      const kept = memory.get(url) ?? localStorage.getItem(KEPT + url);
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
      this.at = new Date().toTimeString().slice(0, 5);
      if (text === this.#text) return;
      this.#text = text;
      memory.set(url, text);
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

// how to read again what is on the page being looked at
const live = new Set();
/** Something typed that a reload would lose. */
export const unsaved = { is: false };
/** Also do this when the page is pulled down. Returns how to stop. */
export function whenPulled(again) {
  live.add(again);
  return () => live.delete(again);
}

/** Read everything on this page again, and load the app itself again when a newer one is installed. */
export async function refresh() {
  const r = await send("/refresh");
  const app = r?.ok ? (await r.json()).app : null;
  if (app && import.meta.env.PROD && app !== new URL(import.meta.url).pathname && !unsaved.is) {
    location.reload();
    return new Promise(() => {});
  }
  if (r) await Promise.all([...live].map((again) => again()));
}

/** Keep panels current while their page is the one being looked at. Use inside $effect. The other
    pages ask once, when there is time, so that there is nothing left to draw when they slide in. */
export function keep(panels, on) {
  if (!on) {
    const soon = setTimeout(() => panels.forEach((p) => p.asked || p.load()), 900);
    return () => clearTimeout(soon);
  }
  // a panel can ask to be left alone, while someone picks from its list
  const ask = (p) => (p.asked && p.hold?.()) || p.load();
  panels.forEach(ask);
  const timers = panels.map((p) => setInterval(() => document.hidden || ask(p), p.seconds * 1000));
  // back in the app: the answers are drawn together, not one after the other through whatever moves
  const back = () => { if (!document.hidden) { moving(200); panels.forEach(ask); } };
  document.addEventListener("visibilitychange", back);
  const stop = whenPulled(() => Promise.all(panels.map((p) => p.hold?.() || p.load())));
  return () => {
    stop();
    timers.forEach(clearInterval);
    document.removeEventListener("visibilitychange", back);
  };
}
