<script>
  import { untrack } from "svelte";
  import { slide } from "svelte/transition";
  import { choose, keep, Panel } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Days from "../lib/Days.svelte";
  import Fold from "../lib/Fold.svelte";
  import Head from "../lib/Head.svelte";
  import Icon from "../lib/Icon.svelte";
  import { limits, renewals, save } from "../lib/plan.svelte.js";
  import Segments from "../lib/Segments.svelte";
  import { open } from "../lib/sheet.svelte.js";
  import Source from "../lib/Source.svelte";
  import { ms, plural, size } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on, aim = null } = $props();
  const about = new Panel("/internet", 600);
  const total = new Panel("/ui/net-total", 60);
  const people = new Panel("/ui/net-people", 60);
  const downloads = new Panel("/ui/net-downloads", 60);
  const setup = new Panel("/ui/net-setup", 600);
  const plan = new Panel("/ui/net-periods", 600);
  const wan = new Panel("/ui/mon-wan", 15);
  let period = $state("current");
  let shown = $state(""); // whose devices are unfolded
  $effect(() => keep([about, total, people, downloads, setup, plan], on));
  $effect(() => { if (about.data?.wan_on) return keep([wan], on); });
  function narrow() {
    const p = new URLSearchParams({ ...(period !== "current" && { period }) });
    for (const x of [total, people, downloads]) x.ask(x.url.split("?")[0] + (p.size ? `?${p}` : ""));
  }
  const v = $derived(total.data?.v);
  const iec = $derived(total.data?.iec);
  const w = $derived(wan.data);
  const rest = () => open("confirm", {
    title: "Pause reading the router?", yes: "Pause 15 min", run: () => save("/wan/pause", "Paused", wan)({ minutes: 15 }),
    text: "It allows one sign-in at a time, so pause when you need its own settings page. Nobody's internet stops, and it goes on by itself.",
  });

  const { now, earlier } = renewals(plan, about, total, people, downloads);
  const { who, pot } = limits(setup, people);
  // the limit of a person, or the shared one their row stands under
  const own = (r) => setup.data?.rows.find((x) => x.key === r.person);
  const shared = (r) => setup.data?.pots.find((x) => `quota:${x.key}` === r.key);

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
        {#if v.boundary}<Fold label="How the first day is counted"><p class="muted">{v.boundary.exact ? `Renewed on ${v.boundary.renewed}, and that day is split at exactly that moment.` : `Renewed on ${v.boundary.renewed}. The router's record is kept per day, so counting starts ${v.boundary.counts_from}. The ${size(v.boundary.lost, iec)} from the day it renewed counts toward the period before.`}</p></Fold>{/if}
      {:else}<h2>Your plan</h2>{/if}<Wait panel={total} height={300} />
    </section>

    {#if about.data?.wan_on}
      <section class="card">
        <div class="head2"><h2>Right now</h2>{#if w && !w.paused_until}<button class="link" onclick={rest}>Pause reading</button>{/if}</div>
        {#if w?.paused_until}
          <p class="muted">The router is not being read for {w.minutes_left} more minutes, so its own settings page can be used.</p>
          <div class="btns"><button class="btn plain" onclick={() => save("/wan/resume", "Reading again", wan)()}>Read it again now</button></div>
        {:else}
          <Source panel={wan} empty={!w?.rows.length} none="Reading the router for the first time…" off="Internet use is not being measured. Turn on monitoring.router in Settings." down="The router is not answering. Check monitoring.router.url and the password.">
            <dl><div><dt>Down</dt><dd>{size(w.rate_rx, w.iec)}/s</dd></div><div><dt>Up</dt><dd>{size(w.rate_tx, w.iec)}/s</dd></div><div><dt>Used since {w.today_from}</dt><dd>{size(w.today, w.iec)}</dd></div></dl>
            <Fold label="{plural(w.rows.length, 'device')} connected"><dl>{#each w.rows as r (r.name)}<div><dt>{r.name}</dt><dd>{r.rx || r.tx ? `${size(r.rx, w.iec)}/s down, ${size(r.tx, w.iec)}/s up` : "Quiet"}</dd></div>{/each}</dl></Fold>
          </Source>
        {/if}
      </section>
    {/if}
  </div>
  <div>
    <section class="card" id="who">
      <h2>Who used it</h2>
      {#if people.data}
        {@const d = people.data}
        {#each d.rows as r (r.key + r.heading)}
          {#if r.heading}
            <button class="person" onclick={() => shared(r) && pot(shared(r))}><span class="line"><strong>{r.label}, shared</strong><span class="nowrap">{size(r.used, d.iec)}{r.allocation ? ` of ${size(r.allocation, d.iec)}` : ""}</span></span><Bar pct={r.width} tone={r.tone || "neutral"} tick={r.tick} label={r.label} thin /></button>
          {:else}
            <button class="person" class:member={r.member} aria-expanded={shown === r.key} onclick={() => (shown = shown === r.key ? "" : r.key)}><span class="line"><strong>{r.label}</strong><span class="nowrap">{size(r.used, d.iec)}{#if r.allocation}{" "}<span class="muted">of {size(r.allocation, d.iec)}</span>{/if}</span></span><Bar pct={r.width} tone={r.tone || "neutral"} tick={r.tick} label={r.label} thin /></button>
            {#if shown === r.key}
              <div class="devices" transition:slide={{ duration: ms(300) }}>
                {#each r.devices as x (x.host)}
                  <div class="line mid"><span class="long">{x.host}<br /><span class="muted">{size(x.total, d.iec)}</span></span>
                    {#if d.people.length}<select class="small" aria-label="Who {x.host} belongs to" value={x.owner} onchange={(e) => choose(e, x.owner, (person) => save("/quota/assign", "Saved", people, total, setup)({ device: x.host, person }))}><option value="">Nobody</option>{#each d.people as p (p.key)}<option value={p.key}>{p.name}</option>{/each}</select>{/if}</div>
                {/each}
                {#each r.moves as m, i (i)}<div class="line mid"><span class="long">{m.name}<br /><span class="muted">{m.into ? `downloaded by ${m.other}, counts here` : `counts toward ${m.other} instead`}</span></span><span class="nowrap">{m.into ? "+" : "−"}{size(m.bytes, d.iec)}</span></div>{/each}
                {#if !r.devices.length && !r.moves.length}<p class="muted">Nothing used in this period.</p>{/if}
                {#if own(r)}<div class="btns"><button class="btn plain" onclick={() => who(own(r))}>Edit limit</button></div>{/if}
              </div>
            {/if}
          {/if}
        {:else}<p class="muted">Nothing recorded in this period yet.</p>{/each}
        {#if d.rows.length}
          {#if d.sums.ok}<p class="muted">Adds up to {size(d.sums.household, d.iec)}, the router's total.</p>
          {:else}<p class="bad">These add up to {size(d.sums.attributed, d.iec)}, but the router measured {size(d.sums.household, d.iec)}. Something is counted wrongly.</p>{/if}
          {#if !d.people.length}<p class="muted">Add people under "People and renewals" to say whose device is whose.</p>{/if}
          {#if d.result.dropped}<p class="muted">{size(d.result.dropped, d.iec)} of downloads could not be moved: more was marked than the device used in this period.</p>{/if}
          {#if d.result.before_record}<p class="muted">{size(d.result.before_record, d.iec)} of downloads are from before recording began{d.first_day ? ` on ${d.first_day}` : ""}, so they move nothing.</p>{/if}
          {#if d.unknown.length}<p class="muted">Some downloads count toward shares that no longer exist ({d.unknown.join(", ")}). They stay with their device.</p>{/if}
        {/if}
      {/if}<Wait panel={people} height={260} />
    </section>
    <section class="card">
      <a class="go" href="/downloads"><span><strong>Downloads and history</strong><span class="muted">{#if downloads.data}{downloads.data.count ? `${plural(downloads.data.count, "download")} in this period, ${size(downloads.data.total, downloads.data.iec)}` : "No downloads in this period"}{:else}&nbsp;{/if}</span></span><Icon name="right" /></a>
      <a class="go" href="/plan"><span><strong>People and renewals</strong><span class="muted">Who shares the plan, their limits, and when it renewed</span></span><Icon name="right" /></a>
    </section>
  </div>
</div>

<style>
  .person { display: block; width: calc(100% + 16px); margin: 0 -8px; padding: 9px 8px; border-radius: 12px; background: none; color: inherit; text-align: left; transition: background .25s; }
  .person:active { background: var(--raise); transition: none; }
  .member { width: calc(100% - 6px); margin-left: 14px; }
  .go { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; color: inherit; text-decoration: none; }
  .go > span { display: grid; gap: 1px; } .go .muted { font-size: 14px; }
  strong { font-weight: 500; overflow-wrap: anywhere; }
  .mid { align-items: center; padding: 6px 0; }
  .long { min-width: 0; overflow-wrap: anywhere; }
  .devices { padding: 0 0 8px 12px; }
  .devices .btns { padding-top: 6px; }
  section { scroll-margin-top: 12px; }
</style>
