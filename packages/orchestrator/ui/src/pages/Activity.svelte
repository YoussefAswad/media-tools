<script>
  import { untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { fade, fly, slide } from "svelte/transition";
  import { act, keep, Panel, read } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Icon from "../lib/Icon.svelte";
  import Row from "../lib/Row.svelte";
  import Segments from "../lib/Segments.svelte";
  import { finding, found, open } from "../lib/sheet.svelte.js";
  import { arrive, ms, size } from "../lib/util.js";
  import Worker from "../lib/Worker.svelte";
  import Wait from "../lib/Wait.svelte";

  let { on, changed, aim = null } = $props();
  const worker = new Panel("/ui/worker", 4);
  const failed = new Panel("/ui/failed", 5);
  const stuck = new Panel("/ui/queue-stuck", 30);
  const queue = new Panel("/ui/queue", 5);
  const paused = new Panel("/ui/queue-paused", 30);
  const speed = new Panel("/ui/speed", 60);
  const active = new Panel("/ui/active", 3);
  const done = new Panel("/ui/history", 10);
  const files = new Panel("/ui/library-summary", 60);

  let q = $state("");
  let app = $state("");
  let result = $state("");
  let older = $state.raw([]); // pages after the first, which is the only one kept current
  let page = $state(1);
  let rest = $state(false);
  let gone = $state.raw(new Set()); // pressed, so already on its way out of the list

  const ask = (path, extra = {}) => {
    const p = new URLSearchParams(Object.entries({ q: q.trim(), app, ...extra }).filter(([, v]) => v));
    return p.size ? `${path}?${p}` : path;
  };
  let typing;
  function search() { clearTimeout(typing); typing = setTimeout(narrow, 220); }
  function narrow() {
    older = [];
    page = 1;
    failed.ask(ask("/ui/failed"));
    queue.ask(ask("/ui/queue"));
    paused.ask(ask("/ui/queue-paused"));
    active.ask(ask("/ui/active"));
    done.ask(ask("/ui/history", { result }));
  }
  $effect(() => { changed; return keep([worker, failed, stuck, queue, speed, paused, active, done, files], on); });

  // came from somewhere else with something to look for
  $effect(() => { const words = found(aim); if (words != null) untrack(() => { q = words; narrow(); }); });

  async function further() {
    const url = ask("/ui/history", { result, page: page + 1 });
    const mine = older;
    try {
      const more = JSON.parse(await read(url));
      if (mine !== older) return; // the filters changed meanwhile
      older = [...older, ...more.rows];
      page += 1;
    } catch { /* the line on top says so */ }
  }
  const history = $derived.by(() => {
    const seen = new Set();
    return [...(done.data?.rows ?? []), ...older].filter((r) => !seen.has(r.id) && seen.add(r.id));
  });

  async function press(key, url, ...panels) {
    gone = new Set(gone).add(key);
    await act(url);
    await Promise.all(panels.map((p) => p.load()));
    const left = new Set(gone);
    left.delete(key);
    gone = left;
  }
  const job = (r, img) => open("job", { id: r.id, title: r.label, picture: r.picture, text: r.text }, img);
  const title = (r, img) => open("title", { title: r.d.title, picture: r.picture, downloads: [r.brief], lines: [r.kind] }, img);
  const stop = (d) => press(d.hash, `/queue/${d.hash}/stop`, queue, paused);
  const start = (d) => open("confirm", {
    title: `Download ${d.title}?`, yes: "Download", run: () => press(d.hash, `/queue/${d.hash}/start`, queue, paused),
    text: `It uses ${size(d.left, paused.data.iec)} of the internet plan${paused.data.plan ? `, which has ${paused.data.plan} left` : ""}.`,
  });
  const replace = (d) => open("confirm", {
    title: "Look for another one?", yes: "Replace", danger: true, run: () => press(d.hash, `/queue/${d.hash}/replace`, stuck, queue),
    text: `This deletes the download of ${d.title}. The new one can start right away and use the internet plan.`,
  });
  const remove = (j) => open("confirm", {
    title: "Remove it from the list?", yes: "Remove", danger: true, text: "The file itself is not touched.",
    run: () => press(j.id, `/jobs/${j.id}/delete`, failed),
  });
  const removeAll = () => open("confirm", {
    title: "Remove them all from the list?", yes: "Remove all", danger: true, text: "Every failed and cancelled job goes. The files themselves are not touched.",
    run: async () => { await act("/jobs/clear-dead"); failed.load(); done.load(); },
  });
  const retryAll = async () => { await act("/jobs/retry-dead"); failed.load(); active.load(); };
  const stopAll = () => open("confirm", {
    title: `Pause ${going.length} downloads?`, yes: "Pause all", text: "Each one waits until you resume it.",
    run: async () => { await act("/queue/stop-all"); queue.load(); paused.load(); },
  });
  let wish = $state(null); // the speed that was pressed, until the answer is there
  async function pace(slow) {
    wish = slow;
    await act("/speed", { slow });
    await speed.load();
    wish = null;
  }
  const going = $derived((queue.data?.rows ?? []).filter((r) => ["running", "stalled", "waiting"].includes(r.d.state)));
  const here = (rows, key = (r) => r.id) => (rows ?? []).filter((r) => !gone.has(key(r)));
  // free space and plan against what the paused ones still need
  const room = $derived.by(() => {
    const p = paused.data;
    if (!p) return [];
    return [[p.left, "left in the plan"], [p.free, "free on the disk"]].filter(([n]) => n != null).map(([n, words]) => ({ text: `${size(Math.max(0, n), p.iec)} ${words}`, short: n < p.total }));
  });
  const nothing = $derived(q.trim() && [queue, paused, active, done, failed].every((p) => p.data && p.url.includes("q=")) &&
    !queue.data.rows.length && !paused.data.rows.length && !active.data.running.length && !active.data.waiting.length && !done.data.rows.length && !failed.data.jobs.length);
  const waits = $derived(paused.data ? here([...paused.data.rows, ...paused.data.rest], (r) => r.d.hash) : []);
</script>

<Worker panel={worker} title="Activity" />
{#if here(failed.data?.jobs).length}
  <section class="card alert" transition:slide={{ duration: ms(300) }}>
    <h2>{failed.data.count} failed</h2>
    {#each here(failed.data.jobs) as j (j.id)}
      <div class="item" animate:flip={{ duration: ms(300) }} out:fade={{ duration: ms(160) }}>
        <div class="line"><strong>{j.label}</strong><span class="muted">{j.when}</span></div><p>Tried {j.tries}. {j.error.slice(0, 240)}</p>
        <div class="btns"><button class="btn" class:plain={failed.data.count > 1} onclick={() => press(j.id, `/jobs/${j.id}/retry`, failed, active)}>Try again</button>
          <button class="btn plain" onclick={() => remove(j)}>Remove</button><button class="btn plain" onclick={() => job(j)}>Details</button></div>
      </div>
    {/each}
    {#if failed.data.count > 1 && !failed.data.narrowed}<div class="btns all"><button class="btn" onclick={retryAll}>Try all again</button><button class="btn plain" onclick={removeAll}>Remove all</button></div>{/if}
  </section>
{/if}
{#if here(stuck.data?.rows, (r) => r.d.hash).length}
  <section class="card alert" transition:slide={{ duration: ms(300) }}>
    <h2>Downloaded, but not imported</h2>
    {#each here(stuck.data.rows, (r) => r.d.hash) as r (r.d.hash)}
      <div class="item"><strong>{r.d.title}</strong><p>{r.d.reason}</p>
        <div class="btns"><button class="btn" onclick={() => replace(r.d)}>Look for another</button>{#if r.url}<a class="btn plain" href={r.url} target="_blank" rel="noopener">Open {r.app}</a>{/if}</div></div>
    {/each}
  </section>
{/if}

<div class="tools">
  <input type="search" placeholder="Search by title or file" aria-label="Search" bind:value={q} oninput={search} />
  <Segments label="Kind" bind:value={app} onpick={narrow} options={[["", "All"], ["radarr", "Movies"], ["sonarr", "Episodes"]]} />
</div>

<section class="card">
  <div class="head2"><h2>Downloading</h2>
    {#if speed.data?.slow != null}<Segments label="Speed" value={wish ?? (speed.data.slow ? "1" : "0")} onpick={pace} options={[["1", "Slow"], ["0", "Full speed"]]} />{/if}</div>
  {#if speed.data?.text}<p class="muted pace">{speed.data.text}</p>{/if}
  {#if queue.data}
    {#if queue.data.silence}<p class="bad">{queue.data.silence}</p>{/if}
    {#each here(queue.data.rows, (r) => r.d.hash) as r (r.d.hash)}
      <div animate:flip={{ duration: ms(360) }} in:fly={{ y: 20, duration: ms(300) }} out:fade={{ duration: ms(160) }}>
        <Row picture={r.picture} title={r.d.title} side="{Math.round(r.d.pct)}%" text={r.words} bad={r.d.state === "stuck"} big onopen={(img) => title(r, img)}>
          <Bar pct={r.d.pct} label={r.d.title} thin />
          {#if ["running", "stalled", "waiting"].includes(r.d.state)}<button class="btn plain" onclick={() => stop(r.d)}>Pause</button>{/if}
        </Row></div>
    {:else}{#if !queue.data.silence}<p class="muted">{queue.data.narrowed ? "No running download matches." : "Nothing is downloading."}</p>{/if}{/each}
  {/if}<Wait panel={queue} height={24} />
  {#if going.length > 1 && !queue.data.narrowed}<button class="btn plain wide" onclick={stopAll}>Pause all</button>{/if}
  {#if waits.length}
    <button class="link fold" aria-expanded={rest} onclick={() => (rest = !rest)}><i class:turn={rest}>›</i>{waits.length} paused, {size(paused.data.total, paused.data.iec)} to download</button>
    {#if room.length}<p class="room">{#each room as r, i (r.text)}{i ? ", " : ""}<span class={r.short ? "bad" : "muted"}>{r.text}{r.short ? ", not enough" : ""}</span>{/each}</p>{/if}
    {#if rest}
      <div transition:slide={{ duration: ms(380) }}>
        {#each waits as r (r.d.hash)}
          <div animate:flip={{ duration: ms(360) }} out:fly={{ x: 60, duration: ms(220) }}>
            <Row picture={r.picture} title={r.d.title} text="{r.kind}, {size(r.d.left, paused.data.iec)}{r.d.pct >= 1 ? ' left' : ''}" onopen={(img) => title(r, img)}>
              {#snippet after()}<button class="btn plain" aria-label="Resume {r.d.title}" onclick={() => start(r.d)}>Resume</button>{/snippet}</Row></div>
        {/each}
      </div>
    {/if}
  {/if}
</section>

{#if nothing}
  <section class="card"><h2>Nothing here matches "{q.trim()}"</h2><p class="muted">Look for it somewhere else:</p>
    <div class="btns"><a class="btn plain" href={finding("/library", q.trim())}>In the files</a><a class="btn plain" href={finding("/downloads", q.trim())}>In past downloads</a></div></section>
{/if}

<section class="card">
  <h2>Now and next</h2>
  {#if active.data}
    {#each active.data.running as j (j.id)}
      <div transition:slide={{ duration: ms(300) }}><Row picture={j.picture} title={j.label} text={[j.step, j.note].filter(Boolean).join(", ")} big onopen={(img) => job(j, img)}>
        {#if j.progress != null}<Bar pct={j.progress} label={j.label} thin />{/if}</Row></div>
    {/each}
    {#each here(active.data.waiting) as j (j.id)}
      <div animate:flip={{ duration: ms(360) }} in:fly={{ y: 20, duration: ms(300) }} out:fly={{ x: 60, duration: ms(220) }}>
        <Row picture={j.picture} title={j.label} text={j.note} onopen={(img) => job(j, img)}>
          {#snippet after()}<button class="btn plain" aria-label="Cancel {j.label}" onclick={() => press(j.id, `/jobs/${j.id}/cancel`, active, done)}>Cancel</button>{/snippet}</Row></div>
    {/each}
    {#if active.data.more}<p class="muted">And {active.data.more} more waiting. Search to find one.</p>{/if}
    {#if !active.data.running.length && !active.data.waiting.length}<p class="muted">{active.data.narrowed ? "Nothing running or waiting matches." : active.data.paused ? "Processing is paused, and nothing is waiting." : "Nothing to do. New downloads start here on their own."}</p>{/if}
  {/if}<Wait panel={active} height={46} />
</section>

{#if files.data}
  {@const c = files.data.c}
  <section class="card">
    <a class="go" href="/library"><span><strong>Clean-up</strong><span class="muted">{files.data.running.length ? "Scanning the library" : !c.total ? "No files looked at yet" : c.needs ? `${c.needs} of ${c.total} files could be cleaned up` : `All ${c.total} files are fine`}{!files.data.running.length && files.data.last_scan ? `, checked ${files.data.last_scan}` : ""}</span></span><Icon name="right" /></a>
  </section>
{/if}

<section class="card">
  <div class="head2"><h2>Finished</h2><Segments label="Result" bind:value={result} onpick={narrow} options={[["", "All"], ["changed", "Changed"], ["problem", "Problems"]]} /></div>
  {#if done.data}
    {#each history as r, i (r.id)}
      <div animate:flip={{ duration: ms(380) }} in:fly={arrive(i % 25)} out:fade={{ duration: ms(140) }}>
        <Row picture={r.picture} title={r.label} side={r.when} text={r.text} bad={r.failed} onopen={(img) => job(r, img)} /></div>
    {:else}<p class="muted">{done.data.narrowed ? "Nothing finished matches." : "Nothing processed yet."}</p>{/each}
    {#if page < done.data.pager.pages}<button class="btn plain wide" onclick={further}>Show more</button>{/if}
  {/if}<Wait panel={done} height={600} />
</section>

<style>
  .tools { display: grid; justify-items: start; gap: 12px; margin-bottom: 14px; }
  .item + .item { margin-top: 16px; }
  .item p { margin: 2px 0 0; overflow-wrap: anywhere; }
  .btns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .all { margin-top: 18px; }
  .pace { margin-bottom: 8px !important; font-size: 14px; }
  .room { margin: -6px 0 6px 18px !important; font-size: 14px; }
  .fold { padding: 12px 0; margin: 0; }
  .fold i { display: inline-block; width: 18px; font-style: normal; font-size: 20px; line-height: 1; transition: transform .3s var(--spring); transform-origin: 30% 55%; }
  .fold .turn { transform: rotate(90deg); }
  .wide { width: 100%; margin-top: 12px; }
</style>
