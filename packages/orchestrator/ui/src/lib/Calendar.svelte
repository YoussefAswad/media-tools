<script>
  // One week or month at a time. Swipe it or use the arrows; the ones on both sides are fetched ahead.
  // "week" below is whichever of the two is shown.
  import { tick, untrack } from "svelte";
  import { fade } from "svelte/transition";
  import { moving as quiet, read, whenPulled } from "./api.svelte.js";
  import Icon from "./Icon.svelte";
  import Row from "./Row.svelte";
  import { open } from "./sheet.svelte.js";
  import { appOf, ms, SPRING } from "./util.js";

  let { app, on, by = "week" } = $props();
  const kept = new Map();
  let week = $state.raw(null);
  let before = $state.raw(null); // the weeks on both sides, drawn ahead
  let after = $state.raw(null);
  let chosen = $state("");
  let trouble = $state(false);
  let track = $state();
  let asked = 0;
  let moving = false;

  async function get(at) {
    const url = `/ui/calendar?${new URLSearchParams({ ...(at || by === "month" ? { [by]: at } : {}), ...(app && { app }) })}`;
    const old = kept.get(url);
    if (old && Date.now() - old.at < 300000) return old.data;
    const data = JSON.parse(await read(url));
    kept.set(url, { at: Date.now(), data });
    return data;
  }
  const around = (data) => Promise.all([data.earlier, data.later].map((w) => (w ? get(w).catch(() => null) : null)));

  async function show(at) {
    const mine = ++asked;
    try {
      const data = await get(at);
      if (mine !== asked) return;
      trouble = false;
      if (week?.cells[0].date !== data.cells[0].date) chosen = data.chosen;
      if (week?.at !== data.at || week.cells.length !== data.cells.length) before = after = null; // one of them may be the new middle
      week = data;
      const sides = await around(data);
      if (mine === asked) [before, after] = sides;
    } catch {
      if (mine === asked) trouble = true;
    }
  }
  let was = untrack(() => by);
  $effect(() => {
    app;
    on;
    by;
    untrack(() => {
      if (was === by) return void show(week?.at ?? "");
      was = by; // from one view to the other: the chosen day stays
      jump(chosen);
    });
  });
  /** Go to the week or month of a day, with that day chosen. */
  export async function jump(day) {
    await show(day);
    if (week?.cells.some((c) => c.date === day)) chosen = day;
  }

  $effect(() => on && whenPulled(() => { kept.clear(); return show(week?.at ?? ""); }));

  // each week by itself: as one wide strip Firefox would not give them to the graphics chip
  const at = (px) => ({ transform: `translateX(${px}px)` });
  const place = (px) => { for (const w of track.children) w.style.transform = px ? at(px).transform : ""; };
  /** Slide to the week on one side, from wherever the finger left it; 0 goes back. */
  async function slide(dir, px = 0) {
    const next = dir > 0 ? after : before;
    if (moving || (dir && !next)) dir = 0;
    if (moving) return;
    moving = true;
    quiet(ms(380));
    const wide = track.parentElement.clientWidth;
    const moves = [...track.children].map((w) => w.animate([at(px), at(-dir * wide)], { duration: ms(dir ? 340 : 240), easing: SPRING, fill: "forwards" }));
    await Promise.allSettled(moves.map((m) => m.finished));
    if (dir) {
      const mine = ++asked;
      if (dir > 0) { before = week; week = after; after = null; } else { after = week; week = before; before = null; }
      chosen = week.chosen;
      around(week).then((sides) => { if (mine === asked) [before, after] = sides; });
    }
    place(0);
    await tick(); // the new middle week is in its place before the old movement is let go
    moves.forEach((m) => m.cancel());
    moving = false;
  }

  let from = null;
  function down(e) { if (!moving) from = { x: e.clientX, at: e.timeStamp, id: e.pointerId, held: false }; }
  function move(e) {
    if (!from) return;
    const dx = e.clientX - from.x;
    if (!from.held && Math.abs(dx) > 8) { from.held = true; track.setPointerCapture(from.id); }
    // nothing on that side: it gives a little, and no more
    if (from.held) place((dx < 0 ? after : before) ? dx : dx / 4);
  }
  function up(e) {
    if (!from) return;
    const dx = e.clientX - from.x, speed = Math.abs(dx) / Math.max(1, e.timeStamp - from.at);
    if (from.held) slide(e.type === "pointerup" && (Math.abs(dx) > 110 || speed > 0.35) ? -Math.sign(dx) : 0, (dx < 0 ? after : before) ? dx : dx / 4);
    from = null;
  }
  const day = $derived(week?.lists.find((l) => l.date === chosen));
</script>

{#if week}
  <div class="head">
    <strong>{week.title}</strong>
    <button class="btn plain" onclick={() => show("").then(() => (chosen = week.chosen))}>Today</button>
    <button class="btn plain round" aria-label="Earlier {by}" disabled={!week.earlier} onclick={() => slide(-1)}><Icon name="left" /></button>
    <button class="btn plain round" aria-label="Later {by}" disabled={!week.later} onclick={() => slide(1)}><Icon name="right" /></button>
  </div>
  {#if week.silence}<p class="bad">{week.silence}</p>{/if}
  <div class="names" aria-hidden="true">{#each week.names as n (n)}<b>{n}</b>{/each}</div>
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="stage">
    <div class="track" class:month={by === "month"} bind:this={track} onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
      {#each [before, week, after] as w, side (w ? `${w.cells.length} ${w.at}` : side)}
        <div class="week" inert={w !== week}>
          {#each w?.cells ?? [] as c (c.date)}
            <button aria-pressed={w === week && c.date === chosen} aria-label={c.label} class:now={c.today} class:has={c.pictures.length} class:outside={c.outside} onclick={() => (chosen = c.date)}>
              {#each c.pictures.slice(0, w.cells.length > 7 ? 1 : 2) as p (p)}<img src={p} alt="" draggable="false" decoding="async" class:half={w.cells.length === 7 && c.pictures.length === 2} />{/each}
              <span>{c.number}</span>{#if w.cells.length > 7 ? c.count > 1 : c.badge}<i>{w.cells.length > 7 ? c.count : c.badge}</i>{/if}
            </button>
          {/each}
        </div>
      {/each}
    </div>
  </div>
  {#key day?.date}
    <div in:fade={{ duration: ms(220) }}>
      <h3>{day?.heading}</h3>
      {#each day?.rows ?? [] as r, i (r.title + i)}
        <Row picture={r.picture} title={r.title} side={r.time} dot={r.have} text={[r.what, r.state].filter(Boolean).join(". ")}
          onopen={(img) => open("title", { title: r.title, picture: r.picture, links: r.links, downloads: r.downloads, known: appOf(r.picture) === "radarr", lines: [[day.heading, r.time].filter(Boolean).join(", "), [r.what, r.state].filter(Boolean).join(". ")] }, img)} />
      {:else}
        <p class="muted">Nothing on this day.</p>
      {/each}
    </div>
  {/key}
{:else if trouble}
  <p class="muted">The calendar could not be loaded.</p>
{:else}
  <div class="bone" style="height: 190px"></div>
{/if}

<style>
  /* days keep a sensible size on a wide screen */
  .names, .stage { max-width: 568px; margin-inline: auto !important; }
  .head { display: flex; align-items: center; gap: 6px; margin-bottom: 12px; }
  .head strong { flex: 1; font-size: 15px; font-weight: 500; }
  .names, .week { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 5px; }
  .names b { text-align: center; font-size: 12.5px; font-weight: 400; color: var(--muted); margin-bottom: 4px; }
  /* sideways drags here change the week, so they must not turn the page */
  .stage { overflow: hidden; margin: -4px -4px; padding: 4px 0; touch-action: pan-y; }
  .track { display: grid; grid-template-columns: repeat(3, 1fr); width: 300%; margin-left: -100%; }
  .track .week { will-change: transform; max-width: none; margin: 0; padding: 0 4px; align-content: start; }
  .week button { position: relative; aspect-ratio: 2 / 3; padding: 0; overflow: hidden; border-radius: 8px; background: var(--raise); color: var(--fg); font-size: 13px; transition: transform .25s var(--spring); }
  /* six rows of squares: every month is as tall, so nothing below jumps */
  .month .week button { aspect-ratio: 1; }
  .month img { object-position: 50% 22%; }
  .month span { top: 2px; left: 2px; min-width: 20px; line-height: 17px; font-size: 12px; }
  .month .week i { right: 2px; bottom: 2px; min-width: 16px; line-height: 16px; font-size: 11.5px; }
  .outside { opacity: .35; }
  .week button:active { transform: scale(.93); }
  .week button[aria-pressed="true"] { box-shadow: 0 0 0 2px var(--accent); }
  img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; user-select: none; }
  .half { height: calc(50% - 1px); object-position: 50% 22%; }
  .half + .half { top: auto; bottom: 0; }
  span { position: absolute; top: 3px; left: 3px; min-width: 22px; padding: 0 4px; border-radius: 6px; line-height: 20px; font-weight: 500; }
  .has span, .week i { background: rgba(0, 0, 0, .72); color: #fff; }
  .now span { background: var(--accent); color: var(--on-accent); }
  .week i { position: absolute; right: 3px; bottom: 3px; min-width: 18px; border-radius: 9px; font-style: normal; line-height: 18px; }
  h3 { margin: 14px 0 2px; font-size: 15px; }
</style>
