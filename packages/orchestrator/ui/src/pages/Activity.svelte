<script>
  import { flip } from "svelte/animate";
  import { fade, fly, slide } from "svelte/transition";
  import { act, keep, Panel, read } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Row from "../lib/Row.svelte";
  import Segments from "../lib/Segments.svelte";
  import { open } from "../lib/sheet.svelte.js";
  import { arrive, ms, size } from "../lib/util.js";
  import Worker from "../lib/Worker.svelte";

  let { on, changed } = $props();
  const worker = new Panel("/ui/worker", 4);
  const failed = new Panel("/ui/failed", 5);
  const stuck = new Panel("/ui/queue-stuck", 30);
  const queue = new Panel("/ui/queue", 5);
  const paused = new Panel("/ui/queue-paused", 30);
  const active = new Panel("/ui/active", 3);
  const done = new Panel("/ui/history", 10);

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
  $effect(() => { changed; return keep([worker, failed, stuck, queue, paused, active, done], on); });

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
  const here = (rows, key = (r) => r.id) => (rows ?? []).filter((r) => !gone.has(key(r)));
  const waits = $derived(paused.data ? here([...paused.data.rows, ...paused.data.rest], (r) => r.d.hash) : []);
</script>

<Worker panel={worker} title="Activity" />
<div class="tools">
  <input type="search" placeholder="Search by title or file" aria-label="Search" bind:value={q} oninput={search} />
  <Segments label="Kind" bind:value={app} onpick={narrow} options={[["", "All"], ["radarr", "Movies"], ["sonarr", "Episodes"]]} />
</div>

{#if here(failed.data?.jobs).length}
  <section class="card alert" transition:slide={{ duration: ms(300) }}>
    <h2>{failed.data.count} failed</h2>
    {#each here(failed.data.jobs) as j (j.id)}
      <div class="item" animate:flip={{ duration: ms(300) }} out:fade={{ duration: ms(160) }}>
        <div class="line"><strong>{j.label}</strong><span class="muted">{j.when}</span></div><p>Tried {j.tries}. {j.error.slice(0, 240)}</p>
        <div class="btns"><button class="btn" onclick={() => press(j.id, `/jobs/${j.id}/retry`, failed, active)}>Try again</button>
          <button class="btn plain" onclick={() => remove(j)}>Remove</button><button class="btn plain" onclick={() => job(j)}>Details</button></div>
      </div>
    {/each}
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

<section class="card">
  <h2>Downloading</h2>
  {#if queue.data}
    {#if queue.data.silence}<p class="bad">{queue.data.silence}</p>{/if}
    {#each here(queue.data.rows, (r) => r.d.hash) as r (r.d.hash)}
      <div animate:flip={{ duration: ms(360) }} in:fly={{ y: 20, duration: ms(300) }} out:fade={{ duration: ms(160) }}>
        <Row picture={r.picture} title={r.d.title} side="{Math.round(r.d.pct)}%" text={r.words} bad={r.d.state === "stuck"} big>
          <Bar pct={r.d.pct} label={r.d.title} thin />
          {#if ["running", "stalled", "waiting"].includes(r.d.state)}<button class="btn plain" onclick={() => stop(r.d)}>Pause</button>{/if}
        </Row></div>
    {:else}{#if !queue.data.silence}<p class="muted">{queue.data.narrowed ? "No running download matches." : "Nothing is downloading."}</p>{/if}{/each}
  {:else}<div class="bone" style="height: 24px"></div>{/if}
  {#if waits.length}
    <button class="link fold" aria-expanded={rest} onclick={() => (rest = !rest)}><i class:turn={rest}>›</i>{waits.length} paused, {size(paused.data.total, paused.data.iec)} to download</button>
    {#if rest}
      <div transition:slide={{ duration: ms(380) }}>
        {#each waits as r (r.d.hash)}
          <div animate:flip={{ duration: ms(360) }} out:fly={{ x: 60, duration: ms(220) }}>
            <Row picture={r.picture} title={r.d.title} text="{r.kind}, {size(r.d.left, paused.data.iec)}{r.d.pct >= 1 ? ' left' : ''}">
              {#snippet after()}<button class="btn plain" aria-label="Resume {r.d.title}" onclick={() => start(r.d)}>Resume</button>{/snippet}</Row></div>
        {/each}
      </div>
    {/if}
  {/if}
</section>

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
  {:else}<div class="bone" style="height: 46px"></div>{/if}
</section>

<section class="card">
  <div class="head2"><h2>Finished</h2><Segments label="Result" bind:value={result} onpick={narrow} options={[["", "All"], ["changed", "Changed"], ["problem", "Problems"]]} /></div>
  {#if done.data}
    {#each history as r, i (r.id)}
      <div animate:flip={{ duration: ms(380) }} in:fly={arrive(i % 25)} out:fade={{ duration: ms(140) }}>
        <Row picture={r.picture} title={r.label} side={r.when} text={r.text} bad={r.failed} onopen={(img) => job(r, img)} /></div>
    {:else}<p class="muted">{done.data.narrowed ? "Nothing finished matches." : "Nothing processed yet."}</p>{/each}
    {#if page < done.data.pager.pages}<button class="btn plain wide" onclick={further}>Show more</button>{/if}
  {:else}<div class="bone" style="height: 600px"></div>{/if}
</section>

<style>
  .tools { display: grid; justify-items: start; gap: 12px; margin-bottom: 14px; }
  .item + .item { margin-top: 16px; }
  .item p { margin: 2px 0 0; overflow-wrap: anywhere; }
  .btns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .fold { padding: 12px 0; margin: 0; }
  .fold i { display: inline-block; width: 18px; font-style: normal; font-size: 20px; line-height: 1; transition: transform .3s var(--spring); transform-origin: 30% 55%; }
  .fold .turn { transform: rotate(90deg); }
  .wide { width: 100%; margin-top: 12px; }
</style>
