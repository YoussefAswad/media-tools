<script>
  import { untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { fade } from "svelte/transition";
  import { act, choose, keep, Panel, read, say } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Days from "../lib/Days.svelte";
  import Fold from "../lib/Fold.svelte";
  import Head from "../lib/Head.svelte";
  import Row from "../lib/Row.svelte";
  import Segments from "../lib/Segments.svelte";
  import { found, open } from "../lib/sheet.svelte.js";
  import { exact, ms, plural, size } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on, aim = null } = $props();
  const about = new Panel("/downloads", 600);
  const house = new Panel("/ui/history-use", 60);
  const list = new Panel("/ui/ledger", 60);
  let want = $state({ range: "", start: "", end: "", q: "", type: "", source: "" });
  let later = $state.raw([]);
  let page = $state(1);
  $effect(() => keep([about, house, list], on));
  const ask = (path, names, extra = {}) => {
    const p = new URLSearchParams(Object.entries({ ...Object.fromEntries(names.map((n) => [n, want[n].trim()])), ...extra }).filter(([, v]) => v));
    return p.size ? `${path}?${p}` : path;
  };
  const DAYS = ["range", "start", "end"], ALL = [...DAYS, "q", "type", "source"];
  const ledger = (extra) => ask("/ui/ledger", ALL, extra);
  function narrow() { later = []; page = 1; house.ask(ask("/ui/history-use", DAYS)); list.ask(ledger()); }
  $effect(() => { const words = found(aim); if (words != null) untrack(() => { want.q = words; want.range = "all"; narrow(); }); });
  let typing;
  const search = () => { clearTimeout(typing); typing = setTimeout(narrow, 220); };
  async function further() {
    const mine = later;
    try {
      const more = JSON.parse(await read(ledger({ page: page + 1 })));
      if (mine !== later) return;
      later = [...later, ...more.rows];
      page += 1;
    } catch { /* the line on top says so */ }
  }
  const rows = $derived.by(() => {
    const seen = new Set();
    return [...(list.data?.rows ?? []), ...later].filter((r) => !seen.has(r.id) && seen.add(r.id));
  });
  const h = $derived(house.data);
  const iec = $derived(list.data?.iec);
  const word = (k) => (k ? k[0].toUpperCase() + k.slice(1) : "Other");

  async function post(url, form, words) {
    const ok = await act(url, form);
    if (ok) { say(words); narrow(); }
    return ok;
  }
  const kinds = (now) => [...new Set([...(about.data?.kinds ?? []), ...(now ? [now] : [])])].map((k) => [k, word(k)]);
  const fields = (r) => [
    { name: "name", label: "Name", value: r.name, required: true },
    { name: "kind", label: "Kind", value: r.kind || "other", options: kinds(r.kind) },
    { name: "downloaded", label: "Downloaded", value: r.down, placeholder: "12.3 GB", half: true },
    { name: "uploaded", label: "Uploaded", value: r.up, placeholder: "500 MB", half: true },
    { name: "completed_at", label: `Finished (${list.data.tz})`, type: "datetime-local", value: r.moment },
    { name: "notes", label: "Notes", value: r.notes },
  ];
  const add = () => open("form", {
    title: "Add a download by hand", yes: "Add download", hint: "Leave the time empty for now.",
    fields: fields({}), send: (f) => post("/downloads/add", { ...f, tz: list.data.tz }, "Added"),
  });
  function details(r) {
    const d = list.data, given = d.devices.includes(r.device_label) ? r.device_label : r.device;
    const own = fields({ ...r, down: exact(r.down, d.iec), up: exact(r.up, d.iec) });
    open("form", {
      title: r.name, yes: "Save", lines: [`${size(r.down, d.iec)} down, ${size(r.up, d.iec)} up`, r.when],
      fields: [...own, { name: "device", label: "Downloaded by", value: given, options: [["", `${d.server_device || "The server"} (default)`], ...[...new Set([...d.devices, ...(given ? [given] : [])])].map((x) => [x, x])] }],
      // an entry edited by hand is no longer kept up to date by qBittorrent, so only real edits are sent
      send: async ({ device, ...f }) => {
        let ok = true;
        if (device !== given) ok = await post(`/quota/attribute/${r.id}`, { device, quota: r.quota }, "Saved");
        if (ok && own.some((x) => f[x.name] !== (x.value ?? ""))) ok = await post(`/downloads/${r.id}/edit`, { ...f, tz: d.tz }, "Saved");
        return ok;
      },
      remove: { label: "Delete entry", title: "Delete this entry?", text: "Its file is not touched.", yes: "Delete", danger: true, run: () => post(`/downloads/${r.id}/delete`, {}, "Deleted") },
    });
  }
</script>

<Head title="Downloads and history" back />

{#if about.data}
  <div class="filters">
    <Segments label="Dates" value={want.start || want.end ? "-" : want.range || (about.data.has_period ? "period" : "30d")} onpick={(r) => { want.range = r; want.start = want.end = ""; narrow(); }}
      options={[...(about.data.has_period ? [["period", "This period"]] : []), ["30d", "30 days"], ["1y", "Year"], ["all", "All"]]} />
  </div>
{/if}
<div class="dates"><Fold label="Pick dates"><div class="pair"><label>From<input class="out" type="date" bind:value={want.start} onchange={narrow} /></label><label>To<input class="out" type="date" bind:value={want.end} onchange={narrow} /></label></div></Fold></div>

<div class="cols">
  <section class="card">
    <h2>Whole house</h2>
    {#if h}
      {#if !h.enabled}<p class="muted">What each device uses is not being measured. Turn on monitoring.router in Settings.</p>
      {:else if !h.rows.length}<p class="muted">Nothing recorded in these dates{h.tracked ? `. Recording began on ${h.tracked.since}` : ""}.</p>
      {:else}
        <p class="figure">{size(h.total, h.iec)}</p><p class="muted">{size(h.down, h.iec)} down, {size(h.up, h.iec)} up</p>
        <Days chart={h.chart} iec={h.iec} />
        {#if h.tracked}<p class="muted">{h.tracked.pct != null ? `About ${h.tracked.pct}% of it was downloads listed on this page. The rest is streaming, updates, browsing and other devices.` : `Recording began on ${h.tracked.since}.`}</p>{/if}
        <Fold label={plural(h.rows.length, "device")}>
          {#each h.rows as r (r.host)}<div class="fact"><div class="line"><strong>{r.host}</strong><span class="nowrap">{size(r.total, h.iec)}</span></div><Bar pct={r.share} tone="neutral" label={r.host} thin />
            <p class="muted">{[`${size(r.rx, h.iec)} down, ${size(r.tx, h.iec)} up`, r.kind, r.addresses > 1 && `Seen under ${r.addresses} addresses`, r.rate && `Using ${size(r.rate, h.iec)}/s now`].filter(Boolean).join(". ")}</p></div>{/each}
        </Fold>
      {/if}
    {/if}<Wait panel={house} height={300} />
  </section>

  <section class="card">
    <div class="head2"><h2>Downloads</h2><button class="link" disabled={!list.data} onclick={add}>Add by hand</button></div>
    <div class="picks"><input type="search" placeholder="Search" aria-label="Search" bind:value={want.q} oninput={search} />
      <select aria-label="Kind" bind:value={want.type} onchange={narrow}><option value="">Any kind</option>{#each kinds() as [k, name] (k)}<option value={k}>{name}</option>{/each}</select>
      <select aria-label="Added" bind:value={want.source} onchange={narrow}><option value="">Added either way</option><option value="qbittorrent">On its own</option><option value="manual">By hand</option></select></div>
    {#if list.data}
      {@const d = list.data}
      <p class="muted">{d.rows.length ? `${plural(d.pager.total, "download")}, ${size(d.total, iec)}. Pick who each one was for.` : "No downloads match."}</p>
      {#each rows as r (r.id)}
        <div animate:flip={{ duration: ms(300) }} in:fade={{ duration: ms(200) }}>
          <Row title={r.name} side={size(r.total, iec)} text="{r.when}. {word(r.kind)}{r.manual ? ', added by hand' : r.edited ? ', edited' : ''}" onopen={() => details(r)} />
          <div class="for"><span class="muted">{r.notes}</span><select class="small" aria-label="Who {r.name} was for" value={r.target ?? ""} onchange={(e) => choose(e, r.target, (quota) => post(`/quota/attribute/${r.id}`, { device: r.device, quota }, "Saved"))}><option value="">{r.default} (default)</option>{#each d.targets as t (t.key)}<option value={t.key}>{t.name}</option>{/each}</select></div>
        </div>
      {/each}
      {#if page < d.pager.pages}<button class="btn plain wide" onclick={further}>Show more ({rows.length} of {d.pager.total})</button>{/if}
    {/if}<Wait panel={list} height={600} />
  </section>
</div>

<style>
  .dates { margin: -14px 4px 8px; }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  label { display: grid; gap: 5px; min-width: 0; font-size: 14px; color: var(--muted); }
  .out { background: var(--card) !important; }
  .picks { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 10px; }
  .picks input { grid-column: 1 / -1; background: var(--raise); }
  .for { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 8px; }
  .wide { width: 100%; margin-top: 12px; }
</style>
