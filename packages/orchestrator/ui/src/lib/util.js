import { cubicOut } from "svelte/easing";

const calm = matchMedia("(prefers-reduced-motion: reduce)");
/** A duration, or none at all for someone who asked their device for less motion. */
export const ms = (n) => (calm.matches ? 0 : n);
export const isCalm = () => calm.matches;
/** Quick to start, slow to settle: how things move when a finger lets go of them. */
export const SPRING = "cubic-bezier(.2,.9,.25,1)";

export function size(n, iec) {
  n = Math.abs(n || 0);
  const base = iec ? 1024 : 1000;
  const units = iec ? ["B", "KiB", "MiB", "GiB", "TiB", "PiB"] : ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  while (n >= base && i < units.length - 1) { n /= base; i++; }
  return `${i ? n.toFixed(2).replace(/\.00$/, "") : Math.round(n)} ${units[i]}`;
}

/** With both decimals, as the server writes it: a form sends this back to say "unchanged". */
export const exact = (n, iec) => size(n, iec).replace(/^(\d+) (?!B$)/, "$1.00 ");
export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Rows arrive one after another the first time. */
export const arrive = (i) => ({ y: 18, duration: ms(340), delay: ms(Math.min(i, 9) * 32), easing: cubicOut });
export const appOf = (picture) => picture?.split("/")[2];
