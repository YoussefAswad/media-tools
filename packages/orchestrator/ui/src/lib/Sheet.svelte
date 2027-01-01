<script>
  // Comes up from the bottom, follows the finger down, and lets go. The picture that was pressed
  // travels from its place in the list to its place here, and back.
  import { onMount, untrack } from "svelte";
  import { fade } from "svelte/transition";
  import { act, read, say } from "./api.svelte.js";
  import Bar from "./Bar.svelte";
  import { COLOURS, choose, colour } from "./colours.js";
  import { close } from "./sheet.svelte.js";
  import { ms, SPRING } from "./util.js";

  let { it, apps = [], ondone } = $props();
  // kept as they were: while the sheet leaves, `it` is already gone
  const was = untrack(() => it);
  const kind = was.kind, about = was.props, from = was.from;
  let box = $state();
  let hero = $state();
  let pull = $state(0);
  let held = $state(null);
  let job = $state.raw(null);
  let trouble = $state(false);
  let busy = $state(false);
  let tone = $state(colour());

  const big = $derived(about.banner && from?.classList.contains("wide"));

  const rise = (_, { back = false } = {}) => ({
    duration: ms(back ? 320 : 420),
    // leaves as it came: quick at once, so it carries on from the finger
    easing: (t) => (back ? t ** 4 : 1 - (1 - t) ** 4),
    css: (t, u) => `transform: translateY(calc(${pull * t}px + ${u * 100}%))`,
  });

  // laid out once where it ends, then only moved and scaled, which a phone does without the page
  function travel(img, a, b, radius, done) {
    const c = img.cloneNode();
    c.removeAttribute("class");
    c.style.cssText = `position:fixed;z-index:60;object-fit:cover;margin:0;pointer-events:none;transform-origin:0 0;will-change:transform;left:${b.left}px;top:${b.top}px;width:${b.width}px;height:${b.height}px;border-radius:${radius}`;
    document.body.append(c);
    const start = `translate(${a.left - b.left}px,${a.top - b.top}px) scale(${a.width / b.width},${a.height / b.height})`;
    c.animate([{ transform: start }, { transform: "none" }], { duration: ms(420), easing: SPRING, fill: "both" }).finished.finally(() => { done(); c.remove(); });
  }
  const onScreen = (r) => r.width && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;

  onMount(() => {
    const before = document.activeElement;
    box.focus({ preventScroll: true });
    if (from && hero && ms(1)) {
      const source = from, target = hero;
      const a = source.getBoundingClientRect(), t = target.getBoundingClientRect(), s = box.getBoundingClientRect();
      // where it will be once the sheet, which is still below the screen, has come up
      const b = new DOMRect(t.left, t.top - s.top + innerHeight - s.height, t.width, t.height);
      const radius = getComputedStyle(target).borderRadius;
      source.style.visibility = target.style.visibility = "hidden";
      travel(target, a, b, radius, () => (target.style.visibility = ""));
    }
    if (kind === "job") load();
    return () => before?.focus?.({ preventScroll: true });
  });

  function leave() {
    if (!from) return;
    const source = from, target = hero;
    const b = source.getBoundingClientRect();
    if (!ms(1) || !target || !source.isConnected || !onScreen(b)) { source.style.visibility = ""; return; }
    const radius = getComputedStyle(source).borderRadius;
    travel(target, target.getBoundingClientRect(), b, radius, () => (source.style.visibility = ""));
    target.style.visibility = "hidden";
  }

  async function load() {
    try { job = JSON.parse(await read(`/ui/jobs/${about.id}`)); } catch { trouble = true; }
  }
  async function press(what, words) {
    busy = true;
    if (await act(`/jobs/${about.id}/${what}`)) { say(words); ondone?.(); close(); }
    busy = false;
  }

  function down(e) { if (!e.target.closest("button, a")) { held = { y: e.clientY, at: e.timeStamp }; e.currentTarget.setPointerCapture(e.pointerId); } }
  function move(e) { if (held) pull = Math.max(0, e.clientY - held.y); }
  function up(e) {
    if (!held) return;
    const speed = pull / Math.max(1, e.timeStamp - held.at);
    held = null;
    if (pull > 130 || (pull > 20 && speed > 0.5)) close();
    else pull = 0;
  }
  const arr = $derived(about.picture?.split("/")[2]);
  const link = $derived(apps.find((a) => a.name.toLowerCase() === arr));
</script>

<svelte:window onkeydown={(e) => e.key === "Escape" && close()} />
<button class="scrim" class:light={kind === "more"} aria-label="Close" tabindex="-1" transition:fade|global={{ duration: ms(260) }} style:opacity={held ? Math.max(0.2, 1 - pull / 500) : 1} onclick={close}></button>
<div class="sheet" class:tall={kind === "job"} class:held role="dialog" aria-modal="true" aria-label={about.title} tabindex="-1" bind:this={box}
  in:rise|global out:rise|global={{ back: true }} onoutrostart={leave} style:transform="translateY({pull}px)">
  <div class="grip" role="presentation" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
    <i class="handle"></i>
    {#if big}<img class="banner" bind:this={hero} src={about.banner} alt="" draggable="false" />{/if}
    <div class="top">
      {#if about.picture && !big}<img class="poster" bind:this={hero} src={about.picture} alt="" draggable="false" />{/if}
      <div>
        <h2>{about.title}</h2>
        {#each (about.lines ?? []).filter(Boolean) as l (l)}<p>{l}</p>{/each}
        {#if about.text}<p>{about.text}</p>{/if}
      </div>
    </div>
  </div>

  {#if kind === "job"}
    <div class="scroll">
      {#if job}
        <div in:fade={{ duration: ms(200) }}>
          {#if job.job.status === "processing"}
            <p class="muted">{[job.running.step, job.running.note].filter(Boolean).join(", ")}</p>
            {#if job.running.progress != null}<Bar pct={job.running.progress} label={about.title} />{/if}
          {/if}
          {#if job.over && job.job.error}<p class="bad">{job.job.error}</p>{/if}
          {#each job.steps as s, i (i)}
            <div class="step"><div class="line"><strong>{s.name}</strong><span class="muted">{s.took || s.when}</span></div><p class="muted">{s.text}</p></div>
          {/each}
          <dl><div><dt>Added</dt><dd>{job.added}</dd></div><div><dt>Last change</dt><dd>{job.updated}</dd></div><div><dt>Tried</dt><dd>{job.tries}</dd></div></dl>
        </div>
      {:else if trouble}<p class="muted">This could not be loaded. It may have been removed from the list.</p>
      {:else}<div class="bone" style="height: 120px"></div>{/if}
    </div>
    {#if job}
      <div class="btns">
        {#if ["dead", "failed", "canceled"].includes(job.job.status)}<button class="btn" disabled={busy} onclick={() => press("retry", "Trying again")}>Try again</button>
        {:else if job.job.status === "queued"}<button class="btn" disabled={busy} onclick={() => press("cancel", "Cancelled")}>Cancel it</button>{/if}
        <a class="btn plain" href="/jobs/{about.id}">Full page</a>
      </div>
    {/if}
  {:else if kind === "confirm"}
    <div class="btns two">
      <button class="btn plain" onclick={close}>Cancel</button>
      <button class="btn" class:danger={about.danger} onclick={() => { const run = about.run; close(); run(); }}>{about.yes}</button>
    </div>
  {:else if kind === "more"}
    <nav>{#each about.links as [name, href] (href)}<a {href}>{name}</a>{/each}</nav>
    <h3>Colours</h3>
    <div class="colours" role="group" aria-label="Colours">
      {#each COLOURS as [id, name] (id)}
        <button type="button" data-colour={id} aria-pressed={tone === id} onclick={() => { tone = id; choose(id); }}><span><i></i></span>{name}</button>
      {/each}
    </div>
    {#await about.pace then n}<p class="muted hint">{n} pictures a second in this browser.</p>{/await}
    {#if about.hint}<p class="muted hint">{about.hint}</p>{/if}
  {:else if link}
    <div class="btns"><a class="btn plain" href={link.url} target="_blank" rel="noopener">Open {link.name}</a></div>
  {/if}
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; width: 100%; border-radius: 0; background: rgba(0, 0, 0, .55); }
  .light { background: rgba(0, 0, 0, .25); }
  .sheet { position: fixed; z-index: 50; inset: auto 0 0; max-width: 560px; max-height: 88dvh; margin: 0 auto; display: flex; flex-direction: column; outline: none;
    padding: 0 20px calc(20px + env(safe-area-inset-bottom)); border-radius: 22px 22px 0 0; background: var(--card); will-change: transform; transition: transform .35s var(--spring); }
  .sheet.held { transition: none; }
  .tall { height: 74dvh; }
  .grip { touch-action: none; cursor: grab; }
  .handle { display: block; width: 40px; height: 5px; margin: 0 auto; border: solid transparent; border-width: 10px 0 14px; box-sizing: content-box; border-radius: 0; background: var(--neutral) content-box; background-clip: padding-box; }
  .banner { display: block; width: 100%; aspect-ratio: 2 / 1; object-fit: cover; border-radius: 14px; margin-bottom: 14px; user-select: none; }
  .top { display: flex; gap: 16px; align-items: center; padding-bottom: 16px; }
  .top > div { min-width: 0; }
  .poster { width: 92px; height: 138px; flex: none; object-fit: cover; border-radius: 10px; background: var(--track); user-select: none; }
  h2 { margin: 0; font-size: 19px; font-weight: 700; line-height: 1.25; overflow-wrap: anywhere; }
  .top p { margin: 6px 0 0; color: var(--muted); }
  .scroll { flex: 1; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: none; }
  .step { padding: 8px 0; }
  .step strong { font-weight: 500; }
  .step p { margin: 1px 0 0; font-size: 14px; overflow-wrap: anywhere; }
  .btns { display: flex; gap: 8px; padding-top: 14px; }
  .btns > * { flex: 1; }
  nav { display: grid; }
  nav a { padding: 10px 2px; color: var(--fg); font-size: 16px; font-weight: 500; text-decoration: none; }
  h3 { margin: 10px 0; font-size: 15px; }
  .colours { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px 8px; }
  .colours button { display: grid; justify-items: center; gap: 5px; padding: 0; border-radius: 14px; background: none; color: inherit; font-size: 12.5px; }
  .colours span { display: grid; place-items: end; width: 100%; height: 46px; padding: 8px; border-radius: 12px; background: linear-gradient(90deg, var(--bg) 50%, var(--card) 50%); box-shadow: inset 0 0 0 1px var(--track); }
  .colours i { width: 20px; height: 20px; border-radius: 50%; background: var(--accent); }
  .colours [aria-pressed="true"] span { box-shadow: 0 0 0 2.5px var(--accent); }
  .hint { font-size: 14px; margin: 8px 0 0; }
</style>
