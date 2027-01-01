<script>
  import { untrack } from "svelte";
  import { slide } from "svelte/transition";
  import { act, keep, Panel, say } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Days from "../lib/Days.svelte";
  import Head from "../lib/Head.svelte";
  import Segments from "../lib/Segments.svelte";
  import { open } from "../lib/sheet.svelte.js";
  import { ms, size } from "../lib/util.js";

  let { on, aim = null } = $props();
  const about = new Panel("/internet", 600);
  const total = new Panel("/ui/net-total", 60);
  const people = new Panel("/ui/net-people", 60);
  const downloads = new Panel("/ui/net-downloads", 60);
  const setup = new Panel("/ui/net-setup", 600);
  const plan = new Panel("/ui/net-periods", 600);
  const router = new Panel("/ui/wan-pause", 30);
  let period = $state("current");
  let units = $state("");
  let shown = $state(""); // whose devices are unfolded
  $effect(() => keep([about, total, people, downloads, setup, plan], on));
  $effect(() => { if (about.data?.wan_on) return keep([router], on); });
  function narrow() {
    const p = new URLSearchParams({ ...(period !== "current" && { period }), ...(units && { units }) });
    for (const x of [total, people, downloads]) x.ask(x.url.split("?")[0] + (p.size ? `?${p}` : ""));
  }
  const v = $derived(total.data?.v);
  const iec = $derived(total.data?.iec);

  const save = (url, words, ...panels) => async (form) => {
    const ok = await act(url, form);
    if (ok) say(words);
    await Promise.all(panels.map((p) => p.load()));
    return ok;
  };
  const limit = (r, label) => ({ type: "size", name: "limit", label, value: r.limit, unit: r.unit, units: (setup.data ?? plan.data).units });
  const who = (r) => open("form", {
    title: r.name, yes: "Save", text: r.too_close ? "This limit is close to the whole plan, so the plan could run out before it warns." : "",
    fields: [{ name: "name", label: "Name", value: r.name, required: true, maxlength: 60 }, limit(r, "Limit for each plan period")],
    send: save(`/people/${encodeURIComponent(r.key)}/edit`, "Saved", setup, people),
    remove: { label: "Remove person", title: `Remove ${r.name}?`, text: "Their devices become Not assigned.", yes: "Remove", danger: true, run: () => save(`/people/${encodeURIComponent(r.key)}/delete`, "Removed", setup, people)() },
  });
  const pot = (r) => open("form", {
    title: `${r.name}, shared`, yes: "Save", text: r.default ? "Everyone without a limit of their own counts here." : "",
    fields: [limit(r, "Limit for each plan period")], send: save(`/quota/${encodeURIComponent(r.key)}/limit`, "Saved", setup, people),
  });
  const add = () => open("form", {
    title: "Add a person", yes: "Add person", fields: [{ name: "name", label: "Name", required: true, maxlength: 60 }, limit({ limit: "", unit: setup.data.unit }, "Limit for each plan period")],
    send: save("/people/add", "Added", setup, people),
  });
  const note = (value = "") => ({ name: "note", label: "Note", value, placeholder: "Optional" });
  const size_ = (r) => ({ ...limit(r, "Plan size"), units: plan.data.units });
  const start = (date, time) => [{ name: "start_date", label: "Date", type: "date", value: date, max: plan.data.today, required: true, half: true }, { name: "start_time", label: "Time", type: "time", value: time, required: true, half: true }];
  const every = [about, total, people, downloads, plan];
  const now = () => open("form", {
    title: "Renewed just now", yes: "Start a new period now", fields: [size_(plan.data), note()], send: save("/quota/renew", "A new period has started", ...every),
  });
  const earlier = () => open("form", {
    title: "Renewed earlier", yes: "Save renewal", fields: [...start("", "00:00"), size_(plan.data), note()],
    hint: `Times are in ${plan.data.tz}. The router's days change at ${plan.data.day_change} here. A renewal between two changes is counted from the next one.`,
    send: (f) => save("/quota-periods/add", "Renewal saved", ...every)({ ...f, tz: plan.data.tz }),
  });
  const change = (p) => open("form", {
    title: p.label, yes: "Save", fields: [...start(p.date, p.time), size_(p), note(p.note)], hint: `Times are in ${plan.data.tz}.`,
    send: (f) => save(`/quota-periods/${p.id}/edit`, "Saved", ...every)({ ...f, tz: plan.data.tz }),
    remove: { label: "Delete period", title: "Delete this period?", text: p.label, yes: "Delete", danger: true, run: () => save(`/quota-periods/${p.id}/delete`, "Deleted", ...every)() },
  });

  // arrived by a link to one part of the page
  let went = null;
  $effect(() => {
    if (!on || !aim || went === aim || !people.data || !plan.data || !setup.data || !total.data) return;
    went = aim;
    if (aim.at === "renewed-earlier") untrack(earlier);
    else document.getElementById(aim.at)?.scrollIntoView({ behavior: "smooth" });
  });
</script>

<Head title="Internet" text="Every device at home, measured at the router" />

{#if about.data && !about.data.wan_on}<section class="card"><p class="muted">The router is not being read, so usage is not measured. Turn on monitoring.router in Settings.</p></section>{/if}
<div class="filters">
  <Segments label="Period" bind:value={period} onpick={narrow} options={[["current", "This period"], ...(about.data?.has_previous ? [["previous", "Previous"]] : []), ["all", "All time"]]} />
  {#if about.data}<Segments label="Units" value={units || (about.data.default_iec ? "iec" : "si")} onpick={(u) => { units = u; narrow(); }} options={[["si", "GB"], ["iec", "GiB"]]} />{/if}
</div>

<div class="cols">
  <div>
    {#if v?.stale}
      <section class="card alert" transition:slide={{ duration: ms(300) }}><h2>This period is {v.age_days} days old</h2><p>Plans usually renew every month. If yours has, say when and the count starts from there.</p>
        <div class="btns"><button class="btn" disabled={!plan.data} onclick={earlier}>Renewed earlier</button><button class="btn plain" disabled={!plan.data} onclick={now}>Renewed just now</button></div></section>
    {/if}
    <section class="card">
      {#if v}
        <h2>{!v.current ? (v.since ? `${v.since} to ${v.until}` : "All time") : v.limit ? "Your plan" : "Used so far"}</h2>
        {#if v.limit}
          <p class="figure" class:bad={v.left < 0}>{size(v.left, iec)} <small>{v.left >= 0 ? "left" : "over the plan"}</small></p>
          <Bar pct={v.pct} tone={v.tone === "ok" ? "" : v.tone} label="Plan used" />
          <p class="muted">{size(v.used, iec)} of {size(v.limit, iec)} used{v.since ? ` since ${v.since}` : ""}, {Math.round(v.pct)}%</p>
        {:else}<p class="figure">{size(v.used, iec)} <small>used</small></p><p class="muted">{v.since ? `Since ${v.since}. ` : ""}{v.current ? "Add your plan size to see what is left." : ""}</p>{/if}
        {#if v.days_left != null}<p class="muted">At {size(v.per_day, iec)} a day, that lasts {v.days_left < 1 ? "less than a day" : Math.round(v.days_left) === 1 ? "about 1 day" : `about ${Math.round(v.days_left)} days`}.</p>{/if}
        {#if !v.measured}<p class="muted">From tracked downloads only: the router has not been recorded yet, so real use is higher.</p>{/if}
        {#if v.missing_from}<p class="muted">Recording began on {v.missing_from}, so anything used before that is missing.</p>{/if}
        <Days chart={total.data.chart} last={v.current ? "Today" : ""} {iec} />
        {#if v.boundary}<p class="muted">{v.boundary.exact ? `Renewed on ${v.boundary.renewed}, and that day is split at exactly that moment.` : `Renewed on ${v.boundary.renewed}. The router's record is kept per day, so counting starts ${v.boundary.counts_from}. The ${size(v.boundary.lost, iec)} from the day it renewed counts toward the period before.`}</p>{/if}
      {:else}<div class="bone" style="height: 300px"></div>{/if}
    </section>

    <section class="card" id="who">
      <h2>Who used it</h2>
      {#if people.data}
        {@const d = people.data}
        {#each d.rows as r (r.key + r.heading)}
          {#if r.heading}
            <div class="fact"><div class="line"><strong>{r.label}, shared</strong><span class="nowrap">{size(r.used, d.iec)}{r.allocation ? ` of ${size(r.allocation, d.iec)}` : ""}</span></div><Bar pct={r.width} tone={r.tone || "neutral"} tick={r.tick} label={r.label} thin /></div>
          {:else}
            <button class="person" aria-expanded={shown === r.key} onclick={() => (shown = shown === r.key ? "" : r.key)}><span class="line"><strong>{r.label}</strong><span class="nowrap">{size(r.used, d.iec)}{#if r.allocation}{" "}<span class="muted">of {size(r.allocation, d.iec)}</span>{/if}</span></span><Bar pct={r.width} tone={r.tone || "neutral"} tick={r.tick} label={r.label} thin /></button>
            {#if shown === r.key}
              <div class="devices" transition:slide={{ duration: ms(300) }}>
                {#each r.devices as x (x.host)}
                  <div class="line mid"><span class="long">{x.host}<br /><span class="muted">{size(x.total, d.iec)}</span></span>
                    {#if d.people.length}<select class="small" aria-label="Who {x.host} belongs to" value={x.owner} onchange={(e) => save("/quota/assign", "Saved", people, total, setup)({ device: x.host, person: e.target.value })}><option value="">Nobody</option>{#each d.people as p (p.key)}<option value={p.key}>{p.name}</option>{/each}</select>{/if}</div>
                {/each}
                {#each r.moves as m, i (i)}<div class="line mid"><span class="long">{m.name}<br /><span class="muted">{m.into ? `downloaded by ${m.other}, counts here` : `counts toward ${m.other} instead`}</span></span><span class="nowrap">{m.into ? "+" : "−"}{size(m.bytes, d.iec)}</span></div>{/each}
                {#if !r.devices.length && !r.moves.length}<p class="muted">Nothing used in this period.</p>{/if}
              </div>
            {/if}
          {/if}
        {:else}<p class="muted">Nothing recorded in this period yet.</p>{/each}
        {#if d.rows.length}
          {#if d.sums.ok}<p class="muted">Adds up to {size(d.sums.household, d.iec)}, the router's total.</p>
          {:else}<p class="bad">These add up to {size(d.sums.attributed, d.iec)}, but the router measured {size(d.sums.household, d.iec)}. Something is counted wrongly.</p>{/if}
          {#if !d.people.length}<p class="muted">Add people under "People and limits" to say whose device is whose.</p>{/if}
          {#if d.result.dropped}<p class="muted">{size(d.result.dropped, d.iec)} of downloads could not be moved: more was marked than the device used in this period.</p>{/if}
          {#if d.result.before_record}<p class="muted">{size(d.result.before_record, d.iec)} of downloads are from before recording began{d.first_day ? ` on ${d.first_day}` : ""}, so they move nothing.</p>{/if}
          {#if d.unknown.length}<p class="muted">Some downloads count toward shares that no longer exist ({d.unknown.join(", ")}). They stay with their device.</p>{/if}
        {/if}
      {:else}<div class="bone" style="height: 260px"></div>{/if}
    </section>
  </div>
  <div>
    <section class="card">
      <div class="head2"><h2>Downloads</h2><a class="link" href="/downloads">All and history</a></div>
      {#if downloads.data}
        {@const d = downloads.data}
        {#if d.rows.length}<p class="muted">{d.count} in this period, {size(d.total, d.iec)}. Pick who each one was for.</p>{/if}
        {#each d.rows as r (r.id)}
          <div class="fact"><div class="line"><strong>{r.name}</strong><span class="nowrap">{size(r.bytes, d.iec)}</span></div>
            <div class="line mid"><span class="muted">{r.day}</span><select class="small" aria-label="Who {r.name} was for" value={r.target ?? ""} onchange={(e) => save(`/quota/attribute/${r.id}`, "Saved", downloads, people)({ device: r.device, quota: e.target.value })}><option value="">{r.default} (default)</option>{#each d.targets as t (t.key)}<option value={t.key}>{t.name}</option>{/each}</select></div></div>
        {:else}<p class="muted">No downloads in this period.</p>{/each}
      {:else}<div class="bone" style="height: 260px"></div>{/if}
    </section>

    <section class="card" id="people">
      <h2>People and limits</h2>
      {#if setup.data}
        <p class="muted">A limit only warns, it never cuts anyone off.</p>
        {#each setup.data.rows as r (r.key)}<button class="press" onclick={() => who(r)}><span class="line"><strong>{r.name}</strong><span class="nowrap">{r.size}</span></span>{#if r.too_close}<span class="muted">Close to the whole plan</span>{/if}</button>{/each}
        {#each setup.data.pots as r (r.key)}<button class="press" onclick={() => pot(r)}><span class="line"><strong>{r.name}, shared</strong><span class="nowrap">{r.size}</span></span>{#if r.default}<span class="muted">Everyone without a limit of their own</span>{/if}</button>{/each}
        <div class="btns"><button class="btn plain" onclick={add}>Add a person</button></div>
      {:else}<div class="bone" style="height: 260px"></div>{/if}
    </section>

    <section class="card" id="plan">
      <h2>Plan and renewals</h2>
      {#if plan.data}
        {#each plan.data.rows as p (p.id)}<button class="press" onclick={() => change(p)}><span class="line"><strong>{p.label}</strong><span class="nowrap">{p.size}</span></span>{#if p.note}<span class="muted">{p.note}</span>{/if}</button>{/each}
        <div class="btns"><button class="btn plain" onclick={now}>Renewed just now</button><button class="btn plain" onclick={earlier}>Renewed earlier</button></div>
        <p class="muted small">Many providers write GB but count GiB. If this page and your provider drift about 7% apart, switch the unit of the plan size.</p>
      {:else}<div class="bone" style="height: 160px"></div>{/if}
    </section>

    {#if about.data?.wan_on}
      <section class="card">
        <h2>Router</h2>
        <p class="muted">It allows one sign-in at a time. Pause reading it when you need its own settings page.</p>
        {#if router.data}
          {@const r = router.data}
          <div class="line mid"><span><i class="dot {r.paused_until ? 'warn' : r.unreachable ? 'fail' : 'ok'}"></i>{r.paused_until ? `Paused, resumes in ${r.minutes_left} min` : r.unreachable ? "Not answering" : "Being read"}</span>
            {#if r.paused_until}<button class="btn plain" onclick={() => save("/wan/resume", "Reading again", router)()}>Resume</button>{:else}<button class="btn plain" onclick={() => save("/wan/pause", "Paused", router)({ minutes: r.default_minutes })}>Pause {r.default_minutes} min</button>{/if}</div>
        {/if}
      </section>
    {/if}
  </div>
</div>

<style>
  .person, .press { display: block; width: calc(100% + 16px); margin: 0 -8px; padding: 9px 8px; border-radius: 12px; background: none; color: inherit; text-align: left; transition: background .25s; }
  .person:active, .press:active { background: var(--raise); transition: none; }
  .press > .muted { font-size: 14px; }
  strong { font-weight: 500; overflow-wrap: anywhere; }
  .mid { align-items: center; padding: 6px 0; }
  .long { min-width: 0; overflow-wrap: anywhere; }
  .devices { padding: 0 0 8px 12px; }
  .small { font-size: 14px; }
  p.small { margin-top: 12px; }
  section { scroll-margin-top: 12px; }
</style>
