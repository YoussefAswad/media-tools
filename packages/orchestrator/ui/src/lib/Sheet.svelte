<script>
  // Comes up from the bottom, follows the finger down, and lets go. The picture that was pressed
  // travels from its place in the list to its place here, and back.
  import { onMount, untrack } from "svelte";
  import { fade } from "svelte/transition";
  import { act, moving, read, say } from "./api.svelte.js";
  import Bar from "./Bar.svelte";
  import Form from "./Form.svelte";
  import { close, open } from "./sheet.svelte.js";
  import Title from "./Title.svelte";
  import { ms, SPRING } from "./util.js";

  let { it, ondone } = $props();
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

  const big = $derived(about.banner && from?.classList.contains("wide"));

  // the lists behind it wait with their news until it is there, or gone
  const rise = (_, { back = false } = {}) => (moving(ms(back ? 440 : 460)), {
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
  // the big card goes with its text on it, which fades as the picture leaves and comes back with it
  function travelWhole(card, a, b, back, done) {
    const c = card.cloneNode(true);
    c.firstElementChild.removeAttribute("style");
    c.setAttribute("aria-hidden", "true");
    c.inert = true;
    c.style.cssText = `position:fixed;z-index:60;margin:0;pointer-events:none;transform-origin:0 0;will-change:transform;left:${a.left}px;top:${a.top}px;width:${a.width}px;height:${a.height}px`;
    document.body.append(c);
    const there = { transform: `translate(${b.left - a.left}px,${b.top - a.top}px) scale(${b.width / a.width},${b.height / a.height})` }, here = { transform: "none" };
    c.lastElementChild.animate([{ opacity: back ? 0 : 1 }, { opacity: back ? 1 : 0 }], { duration: ms(back ? 260 : 180), delay: ms(back ? 120 : 0), fill: "both" });
    c.animate(back ? [there, here] : [here, there], { duration: ms(420), easing: SPRING, fill: "both" }).finished.finally(() => { done(); c.remove(); });
  }
  // what leaves its place while its details are open
  const place = () => (big ? from.parentElement : from);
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
      const shown = () => (target.style.visibility = "");
      if (big) travelWhole(place(), a, b, false, shown);
      else travel(target, a, b, radius, shown);
      place().style.visibility = target.style.visibility = "hidden";
    }
    let again;
    if (kind === "job") {
      load();
      again = setInterval(() => document.hidden || load(), 4000);
    }
    return () => { clearInterval(again); before?.focus?.({ preventScroll: true }); };
  });

  function leave() {
    if (!from) return;
    const source = from, target = hero;
    const b = source.getBoundingClientRect();
    if (!ms(1) || !target || !source.isConnected || !onScreen(b)) { place().style.visibility = ""; return; }
    const radius = getComputedStyle(source).borderRadius;
    const t = target.getBoundingClientRect(), shown = () => (place().style.visibility = "");
    if (big) travelWhole(place(), b, t, true, shown);
    else travel(target, t, b, radius, shown);
    target.style.visibility = "hidden";
  }

  async function load() {
    try { job = JSON.parse(await read(`/ui/jobs/${about.id}`)); } catch { trouble = !job; }
  }
  const again = () => open("confirm", {
    title: "Process it again?", yes: "Process", text: "The file is checked as if it were new. It is only rewritten if something in it should go, and removed audio and subtitles cannot be brought back.",
    run: async () => { if (await act("/rerun", { app_name: job.again.app, path: job.again.path })) { say("In the queue"); ondone?.(); } },
  });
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
</script>

<svelte:window onkeydown={(e) => e.key === "Escape" && close()} />
<button class="scrim" aria-label="Close" tabindex="-1" transition:fade|global={{ duration: ms(260) }} style:opacity={held ? Math.max(0.2, 1 - pull / 500) : 1} onclick={close}></button>
<div class="sheet" class:tall={kind === "job"} class:held role="dialog" aria-modal="true" aria-label={about.title ?? "Job"} tabindex="-1" bind:this={box}
  in:rise|global out:rise|global={{ back: true }} onoutrostart={leave} style:transform="translateY({pull}px)">
  <div class="grip" role="presentation" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
    <i class="handle"></i>
    {#if big}<img class="banner" bind:this={hero} src={about.banner} alt="" draggable="false" />{/if}
    <div class="top">
      {#if (about.picture ?? job?.picture) && !big}<img class="poster" bind:this={hero} src={about.picture ?? job.picture} alt="" draggable="false" />{/if}
      <div>
        <h2>{about.title ?? job?.title ?? "…"}</h2>
        {#each (about.lines ?? []).filter(Boolean) as l (l)}<p>{l}</p>{/each}
        {#if about.text ?? (!about.title && job?.words)}<p>{about.text ?? job.words}</p>{/if}
      </div>
    </div>
  </div>

  {#if kind === "job"}
    <div class="scroll">
      {#if job}
        <div in:fade={{ duration: ms(200) }}>
          {#if job.job.status === "processing"}
            <p class="muted">{[job.running.step, job.running.note].filter(Boolean).join(", ")}</p>
            {#if job.running.progress != null}<Bar pct={job.running.progress} label={job.title} />{/if}
          {/if}
          {#if job.job.error}<p class="bad">{job.job.error}</p>{/if}
          {#each job.steps as s, i (i)}
            <div class="step"><div class="line"><strong>{s.name}</strong><span class="muted">{s.took || s.when}</span></div><p class="muted">{s.text}</p></div>
          {/each}
          <dl><div><dt>Added</dt><dd>{job.added}</dd></div><div><dt>Last change</dt><dd>{job.updated}</dd></div><div><dt>Tried</dt><dd>{job.tries}</dd></div></dl>
          {#if job.steps.at(-1)?.path}<p class="muted path">{job.steps.at(-1).path}</p>{/if}
        </div>
      {:else if trouble}<p class="muted">This could not be loaded. It may have been removed from the list.</p>
      {:else}<div class="bone" style="height: 120px"></div>{/if}
    </div>
    {#if job?.picture}<div class="sites"><Title about={{ picture: job.picture }} only /></div>{/if}
    {#if job}
      <div class="btns">
        {#if ["dead", "failed", "canceled"].includes(job.job.status)}<button class="btn" disabled={busy} onclick={() => press("retry", "Trying again")}>Try again</button>
        {:else if job.job.status === "queued"}<button class="btn" disabled={busy} onclick={() => press("cancel", "Cancelled")}>Cancel it</button>{/if}
        {#if job.again}<button class="btn plain" onclick={again}>Process again</button>{/if}
        {#if job.job.status !== "processing"}<button class="btn plain bad" onclick={() => open("confirm", { title: "Remove it from the list?", text: "The file itself is not touched.", yes: "Remove", danger: true, run: () => press("delete", "Removed") })}>Remove</button>{/if}
      </div>
    {/if}
  {:else if kind === "confirm"}
    <div class="btns two">
      <button class="btn plain" onclick={close}>Cancel</button>
      <button class="btn" class:danger={about.danger} onclick={() => { const run = about.run; close(); run(); }}>{about.yes}</button>
    </div>
  {:else if kind === "form"}<Form {about} />
  {:else if kind === "facts"}
    <div class="scroll"><dl>{#each about.facts as [k, v] (k)}<div><dt>{k}</dt><dd>{v}</dd></div>{/each}</dl><p class="muted path">{about.path}</p></div>
    {#if about.press}<div class="btns"><button class="btn plain" onclick={about.press[1]}>{about.press[0]}</button></div>{/if}
  {:else}<Title {about} {ondone} />
  {/if}
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 40; width: 100%; border-radius: 0; background: rgba(0, 0, 0, .55); }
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
  .sheet > :global(.scroll) { flex: 1; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: none; }
  .path { margin: 6px 0 0; font-size: 13px; overflow-wrap: anywhere; }
  .step { padding: 8px 0; }
  .step strong { font-weight: 500; }
  .step p { margin: 1px 0 0; font-size: 14px; overflow-wrap: anywhere; }
  .sites { padding-top: 14px; }
  .btns { display: flex; gap: 8px; padding-top: 14px; }
  .btns > * { flex: 1; }
</style>
