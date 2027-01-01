// Things that come and go in the middle of a page. Growing something from nothing makes the phone lay
// out everything below it again for every picture. Here the page is laid out once, and what lies below
// glides to its place, which the graphics chip does by itself. Use them as `in:opens out:shuts`.
import { moving } from "./api.svelte.js";
import { ms } from "./util.js";

const EASE = "cubic-bezier(.3,.7,.2,1)";
const going = new WeakMap();

/** What lies around an element, at every level up to the page itself. */
function around(node, main) {
  const found = [];
  const add = (el) => (getComputedStyle(el).display === "contents" ? [...el.children].forEach(add) : found.push(el));
  for (let at = node; at !== main; at = at.parentElement) for (const el of at.parentElement.children) if (el !== at) add(el);
  return found;
}

/** The lower edge of a card and the page under it, which cover what the card does not show yet. */
function edge(card, main) {
  const cap = document.createElement("div"), lip = document.createElement("div");
  const { backgroundColor, borderBottomLeftRadius: r } = getComputedStyle(card);
  const under = Math.max(0, Math.min(innerHeight, main.getBoundingClientRect().bottom - card.getBoundingClientRect().bottom));
  cap.style.cssText = `position:absolute;left:0;right:0;top:calc(100% - ${r});height:calc(${r} + ${under}px);background:var(--bg);pointer-events:none`;
  lip.style.cssText = `height:${r};border-radius:0 0 ${r} ${r};background:${backgroundColor}`;
  cap.append(lip);
  card.style.position = "relative";
  card.append(cap);
  return cap;
}

/** Something in a sheet, which stands on the lower edge of the screen: its top moves, and what lies
    under the newcomer stays where it is. */
function inSheet(node, sheet, glide) {
  const tall = sheet.offsetHeight, shown = node.style.display;
  node.style.display = "none";
  const by = tall - sheet.offsetHeight;
  node.style.display = shown;
  if (by < 0.5) return;
  glide(sheet, by, 0);
  for (let at = node; at !== sheet; at = at.parentElement) for (let el = at.nextElementSibling; el; el = el.nextElementSibling) glide(el, -by, 0);
}

/** Something on a page. Returns the cap when its card has to be uncovered, and whether that is all. */
function onPage(node, main, glide) {
  const page = main.parentElement, top = node.getBoundingClientRect().top;
  const card = node.parentElement.closest(".card"), things = around(node, main), at = page.scrollTop, shown = node.style.display;
  // where everything is with it, and where without
  const look = () => { const top = main.getBoundingClientRect().top; return [card?.offsetHeight ?? 0, ...things.map((el) => el.getBoundingClientRect().top - top)]; };
  const there = look();
  page.style.overflowAnchor = "none";
  node.style.display = "none";
  const gone = look(), origin = main.getBoundingClientRect().top, short = at - page.scrollTop;
  node.style.display = shown;
  page.scrollTop = at;
  page.style.overflowAnchor = "";

  const reach = innerHeight - top; // further than this is off the screen
  const far = (by) => Math.min(by, reach) - by;
  // at the very end of a page there is less to scroll without it, so all of it comes down
  if (short > 0.5) glide(main, short, 0);
  const taller = there[0] - gone[0];
  const cap = card && taller > 0.5 ? edge(card, main) : null;
  if (cap) glide(cap, -taller, far(taller));
  let plain = !!cap; // it can simply be uncovered, unless something in its own card passes over it
  things.forEach((el, i) => {
    const by = there[i + 1] - gone[i + 1];
    if (by < 0.5 || origin + gone[i + 1] > innerHeight) return;
    glide(el, -by, far(by));
    if (card?.contains(el)) plain = false;
  });
  return { cap, card, plain };
}

const FADE = (t) => `opacity: ${t}`;
const FADE_FIRST = (t) => `opacity: ${Math.max(0, 2 * t - 1)}`;
let busy = 0; // how many started in this moment

function move(node, out, duration) {
  const root = node.closest("main, .sheet");
  if (!root || !duration) return { duration, css: FADE };
  const was = going.get(node);
  if (was) { // pressed again on the way: back from where it is
    was.moves.forEach((m) => m.reverse());
    return was.until(out, Math.max(1, was.moves[0].currentTime));
  }
  const box = node.getBoundingClientRect();
  if (box.bottom <= 0 || box.top >= innerHeight || box.right <= 0 || box.left >= innerWidth) return { duration: 0 };
  // a whole list changed, by a search for example: measuring for each of them would take longer than it is worth
  if (!busy) setTimeout(() => (busy = 0));
  if (++busy > 4) return { duration: 0 };

  const moves = [];
  /** From `without`, its place when the newcomer is not there, to `near`, where it is with it or off the screen. */
  const glide = (el, without, near) => {
    const ends = [without, near].map((y) => ({ transform: `translateY(${y}px)` }));
    moves.push(el.animate(out ? ends.reverse() : ends, { duration, easing: EASE, fill: "both", composite: "add" }));
  };
  const { cap, card, plain } = (root.matches("main") ? onPage : inSheet)(node, root, glide) ?? {};
  if (!moves.length) return { duration, css: FADE };

  let stop;
  const until = (leaving, time) => {
    const event = leaving ? "outroend" : "introend";
    stop?.();
    const end = () => { stop(); going.delete(node); moves.forEach((m) => m.cancel()); cap?.remove(); if (cap) card.style.position = ""; };
    const late = setTimeout(end, time + 400); // the whole page may have gone before the event
    node.addEventListener(event, end);
    stop = () => { clearTimeout(late); node.removeEventListener(event, end); };
    moving(time + 40);
    return { duration: time, css: plain ? undefined : leaving ? FADE_FIRST : FADE };
  };
  going.set(node, { moves, until });
  return until(out, duration);
}

export const opens = (node, { duration = 300 } = {}) => move(node, false, ms(duration));
export const shuts = (node, { duration = 300 } = {}) => move(node, true, ms(duration));
