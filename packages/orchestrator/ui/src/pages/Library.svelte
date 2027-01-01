<script>
  import { untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { fade, fly } from "svelte/transition";
  import { act, keep, Panel, read, say } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Head from "../lib/Head.svelte";
  import Row from "../lib/Row.svelte";
  import Segments from "../lib/Segments.svelte";
  import { found, open } from "../lib/sheet.svelte.js";
  import { ms, plural, size } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on, aim = null } = $props();
  const about = new Panel("/library", 600);
  const sum = new Panel("/ui/library-summary", 5);
  let want = $state({ q: "", app: "", status: "needs", reason: "", sort: "impact" });
  const ask = (page = 1) => `/ui/library?${new URLSearchParams(Object.entries({ ...want, q: want.q.trim(), ...(page > 1 && { page }) }).filter(([, v]) => v))}`;
  const list = new Panel(ask(), 60);
  let later = $state.raw([]); // pages after the first
  let page = $state(1);

  // what is ticked, for as long as this tab of the browser is open: a long pick is real work
  const STORE = "lib-selection";
  let picked = $state.raw(new Map());
  try { picked = new Map(JSON.parse(sessionStorage.getItem(STORE) || "[]")); } catch { /* start empty */ }
  function pick(rows, yes) {
    const next = new Map(picked);
    for (const r of rows) yes ? next.set(r.path, { delta: r.delta, known: !!r.known }) : next.delete(r.path);
    keepPicked(next);
  }
  function keepPicked(next) {
    picked = next;
    try { sessionStorage.setItem(STORE, JSON.stringify([...next])); } catch { /* still works in memory */ }
  }

  // never move the list under someone who is picking from it
  list.hold = () => picked.size > 0 || page > 1;
  $effect(() => keep([about, sum, list], on));
  $effect(() => { const words = found(aim); if (words != null) untrack(() => { want.q = words; want.status = ""; narrow(); }); });
  let typing;
  const search = () => { clearTimeout(typing); typing = setTimeout(narrow, 220); };
  function narrow() { later = []; page = 1; list.ask(ask()); }
  async function further() {
    const mine = later;
    try {
      const more = JSON.parse(await read(ask(page + 1)));
      if (mine !== later) return;
      later = [...later, ...more.rows];
      page += 1;
    } catch { /* the line on top says so */ }
  }
  const rows = $derived.by(() => {
    const seen = new Set();
    return [...(list.data?.rows ?? []), ...later].filter((r) => !seen.has(r.path) && seen.add(r.path));
  });
  const can = $derived(rows.filter((r) => r.status === "needs"));
  const c = $derived(sum.data?.c);

  const scan = () => open("form", {
    title: "Scan the library", yes: "Start scan",
    text: "Scanning only looks, it never changes a file. New downloads wait while it runs, and a first scan can take an hour or more. After that only new and changed files are read.",
    fields: [{ name: "root", label: "Where", placeholder: "The whole library, or type a folder", hints: about.data.roots.map((r) => r.path) },
      { name: "full", label: "Read every file again, even unchanged ones", type: "check" }],
    send: async (v) => { const ok = await act("/library/scan", v); if (ok) { say("The scan is in the queue"); sum.load(); } return ok; },
  });

  function clean(all) {
    const m = list.data.matching, cap = list.data.max_enqueue, chosen = [...picked.values()];
    const n = all ? m.count : picked.size;
    const delta = all ? m.delta : chosen.reduce((sum, v) => sum + v.delta, 0);
    const unseen = all ? 0 : [...picked.keys()].filter((p) => !rows.some((r) => r.path === p)).length;
    const unknown = all ? m.unknown : chosen.filter((v) => !v.known).length;
    open("confirm", {
      title: `Clean up ${all ? "all " : ""}${plural(n, "file")}?`, yes: "Clean up", danger: true,
      lines: [
        cap && n > cap && `Only the first ${cap} go in one time.`,
        delta ? `It ${delta < 0 ? "saves" : "adds"} about ${size(delta, sum.data?.iec)}${unknown ? ", or more: " + unknown + " of them are only partly counted" : ""}.` : unknown && `The size change is not known for ${unknown} of them.`,
        unseen && `${unseen} of them ${unseen === 1 ? "is" : "are"} not in the list on the screen.`,
        "Removed audio and subtitles cannot be brought back.",
        "Each file is rewritten in place. This can take hours, and new downloads wait their turn.",
      ],
      run: async () => {
        const form = all ? { select_all: "1", q: want.q.trim(), app_filter: want.app, status: want.status, reason: want.reason } : { paths: [...picked.keys()] };
        if (!(await act("/library/enqueue", form))) return;
        say("In the queue. Activity shows how it goes.");
        if (!all) keepPicked(new Map());
        sum.load();
        narrow();
      },
    });
  }
  const again = (r) => open("confirm", {
    title: `Process ${r.name} again?`, yes: "Process", text: "It is checked as if it were new. It is only rewritten if something in it should go, and removed audio and subtitles cannot be brought back.",
    run: async () => { if (await act("/rerun", { app_name: r.app, path: r.path })) say("In the queue. Activity shows how it goes."); },
  });
  const details = (r) => open("facts", {
    press: r.status !== "queued" && ["Process again", () => again(r)],
    title: r.name, text: r.text, path: r.path,
    facts: [["Size", size(r.size, list.data.iec) + (r.change ? `, ${r.change}` : "")], ["Original language", r.language], ["Cleaned up", r.done], ["Last checked", r.checked]].filter(([, v]) => v),
  });
</script>

<Head title="Clean-up" text="What could go from the files on the disk" back />

<section class="card">
  {#if sum.data}
    {#if sum.data.running.length}
      <h2>Scanning the library</h2>
      {#each sum.data.running as j (j.id)}<p class="muted">{[j.step, j.note].filter(Boolean).join(", ")}</p>{#if j.progress != null}<Bar pct={j.progress} label="Scan" />{/if}{/each}
    {:else if !c.total}<h2>No files looked at yet</h2><p class="muted">{sum.data.scan_waiting ? "The first scan is waiting its turn." : "Scan the library to see what could be cleaned up."}</p>
    {:else if c.needs}
      <h2>{c.needs} of {c.total} files could be cleaned up</h2>
      <dl>
        {#each [["Subtitles to remove", c.subs], ["Audio to convert", c.audio], ["Audio to remove", c.audiodrop]].filter(([, n]) => n) as [name, n] (name)}<div><dt>{name}</dt><dd>{plural(n, "file")}</dd></div>{/each}
        {#if sum.data.change}<div><dt>All of it together</dt><dd>{sum.data.change}</dd></div>{/if}
        {#if c.queued}<div><dt>Waiting in Activity</dt><dd>{c.queued}</dd></div>{/if}
      </dl>
    {:else}<h2>All {c.total} files are fine</h2><p class="muted">Nothing in the library needs cleaning up.</p>{/if}
    {#if c.errors}<p class="bad">{c.errors} could not be read. Choose "Could not be read" below to see them.</p>{/if}
    {#if sum.data.last_scan}<p class="muted">Last checked {sum.data.last_scan}{sum.data.scan_waiting ? ". The next scan is waiting its turn" : ""}.</p>{/if}
  {/if}<Wait panel={sum} height={190} />
  {#if about.data}
    {#if about.data.roots.length}<div class="btns"><button class="btn plain" onclick={scan}>Scan the library</button></div>
    {:else}<p class="bad">{about.data.enabled ? "No folders to scan. Add them under library.roots in Settings." : "The library is switched off. Set library.enabled to true in Settings."}</p>{/if}
  {/if}
</section>

<div class="tools">
  <input type="search" placeholder="Search by file or folder" aria-label="Search" bind:value={want.q} oninput={search} />
  <Segments label="Kind" bind:value={want.app} onpick={narrow} options={[["", "All"], ["radarr", "Movies"], ["sonarr", "Episodes"]]} />
  <div class="picks">
    <select class="out" aria-label="Show" bind:value={want.status} onchange={narrow}>
      <option value="needs">To clean up</option><option value="">Everything</option><option value="queued">Waiting in Activity</option><option value="done">Already cleaned up</option><option value="clean">Fine as they are</option><option value="error">Could not be read</option></select>
    <select class="out" aria-label="Change" bind:value={want.reason} onchange={narrow}>
      <option value="">Any change</option><option value="subs">Remove subtitles</option><option value="audio">Convert audio</option><option value="audiolang">Remove audio</option><option value="remux">Repackage as MKV</option><option value="compat">Fix the compatible track</option></select>
    <select class="out" aria-label="Order" bind:value={want.sort} onchange={narrow}>
      <option value="impact">Most space saved</option><option value="size">Largest</option><option value="name">Name</option><option value="scanned">Last checked</option></select>
  </div>
</div>

<section class="card">
  <div class="head2"><h2>Files</h2>{#if list.data?.matching.count}<button class="link" onclick={() => clean(true)}>Clean up all {list.data.matching.count}</button>{/if}</div>
  {#if list.data}
    {#if can.length}<label class="all"><input type="checkbox" checked={can.every((r) => picked.has(r.path))} onchange={(e) => pick(can, e.target.checked)} />Select the {can.length} shown</label>{/if}
    {#each rows as r (r.path)}
      <div animate:flip={{ duration: ms(300) }} in:fade={{ duration: ms(200) }}>
        <Row title={r.name} text={r.text} bad={r.status === "error"} onopen={() => details(r)}>
          {#snippet before()}{#if r.status === "needs"}<label class="tick"><input type="checkbox" aria-label="Select {r.name}" checked={picked.has(r.path)} onchange={(e) => pick([r], e.target.checked)} /></label>{/if}{/snippet}
        </Row></div>
    {:else}<p class="muted">{list.data.indexed ? "No files match. Choose Everything to see the whole library." : "Nothing here until the first scan."}</p>{/each}
    {#if page < list.data.pager.pages}<button class="btn plain wide" onclick={further}>Show more ({rows.length} of {list.data.pager.total})</button>{/if}
  {/if}<Wait panel={list} height={600} />
</section>

{#if picked.size}
  <div class="bar" transition:fly={{ y: 60, duration: ms(300) }}><button class="btn plain" onclick={() => keepPicked(new Map())}>Clear</button><button class="btn" onclick={() => clean(false)}>Clean up {plural(picked.size, "file")}</button></div>
{/if}

<style>
  .tools { display: grid; justify-items: start; gap: 12px; margin-bottom: 14px; }
  .picks { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; }
  .picks > :first-child { grid-column: 1 / -1; }
  .all { display: flex; align-items: center; gap: 12px; min-height: 44px; }
  .tick { position: relative; display: grid; place-items: center; width: 34px; height: 44px; margin-left: -6px; }
  .wide { width: 100%; margin-top: 12px; }
  .bar { position: sticky; z-index: 2; bottom: calc(86px + env(safe-area-inset-bottom)); display: grid; grid-template-columns: auto 1fr; gap: 8px; padding: 8px; border-radius: 99px; background: var(--raise); box-shadow: 0 4px 18px rgba(0, 0, 0, .3); }
  .bar .plain { background: var(--card); }
</style>
