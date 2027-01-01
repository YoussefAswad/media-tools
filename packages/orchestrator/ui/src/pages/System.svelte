<script>
  import { slide } from "svelte/transition";
  import { keep, Panel } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Days from "../lib/Days.svelte";
  import Fold from "../lib/Fold.svelte";
  import Head from "../lib/Head.svelte";
  import Source from "../lib/Source.svelte";
  import { ms, plural, size } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on } = $props();
  const alerts = new Panel("/ui/mon-alerts", 10);
  const disks = new Panel("/ui/mon-disks", 30);
  const server = new Panel("/ui/mon-system", 15);
  const drives = new Panel("/ui/mon-smart", 60);
  const backups = new Panel("/ui/mon-backups", 60);
  const boxes = new Panel("/ui/mon-containers", 30);
  const events = new Panel("/ui/mon-events", 60);
  $effect(() => keep([alerts, disks, server, drives, backups, boxes], on));
  const bad = $derived(alerts.data?.alerts ?? []);
  const well = $derived(drives.data?.rows?.filter((r) => r.tone === "ok") ?? []);
  const good = $derived(boxes.data?.rows?.filter((r) => r.tone === "ok") ?? []);
</script>

<Head title="System" text={!alerts.data ? "…" : bad.length ? `${plural(bad.length, "thing")} to look at` : "Nothing wrong right now"} />

{#if bad.length}
  <section class="card alert" transition:slide={{ duration: ms(300) }}>
    {#each bad as a (a.label)}<div class="fact"><div class="line"><strong><i class="dot {a.crit ? 'fail' : 'warn'}"></i>{a.label}</strong><span class="muted nowrap">since {a.since}</span></div>{#if a.detail}<p>{a.detail}</p>{/if}</div>{/each}
  </section>
{/if}

{#snippet box(r)}
  <div class="fact"><div class="line"><strong>{r.name}</strong><span class="nowrap"><i class="dot {r.tone}"></i>{r.label}</span></div>
    <p class="muted">{[r.using, r.watched && "Alerts if it stops", r.outdated && "Update available"].filter(Boolean).join(". ")}</p></div>
{/snippet}

{#snippet drive(r)}
  <div class="fact"><div class="line"><strong>{r.name}</strong><span class="nowrap"><i class="dot {r.tone}"></i>{r.health}</span></div><p class="muted">{[r.model, r.facts].filter(Boolean).join(". ")}</p></div>
{/snippet}

<div class="cols">
  <div>
    <section class="card"><h2>Backups</h2>
      <Source panel={backups} height={260} off="Backups are not being watched. Turn on monitoring.backups in Settings." down="The backup report cannot be read. Check monitoring.backups.report.">
        {@const b = backups.data}
        {#each b.rows as r (r.name)}
          <div class="fact"><div class="line"><strong>{r.name}</strong>{#if r.offsite}<span class="muted nowrap">{size(r.uploaded, b.iec)} uploaded</span>{/if}</div>
            {#each r.places as p (p.where)}<div class="line"><span class="muted">{p.where}</span><span class="nowrap"><i class="dot {p.old ? 'fail' : 'ok'}"></i>{p.old ? "Too old, " : ""}{p.when}</span></div>{/each}
            {#if !r.offsite}<div class="line"><span class="muted">Off-site</span><span class="nowrap"><i class="dot warn"></i>No copy yet</span></div>{/if}</div>
        {/each}
        <p>Uploaded {b.last}: <strong>{size(b.last_total, b.iec)}</strong>{#if b.days > 1}<span class="muted"> ({size(b.month, b.iec)} in {b.days} days)</span>{/if}</p>
        <Days chart={b.chart} iec={b.iec} />
        {#each b.biggest.filter(([, items]) => items.length) as [title, items] (title)}
          <Fold label={title}><dl>{#each items as i (i.backup + i.path)}<div><dt title={i.path}>{i.name} ({i.backup})</dt><dd>about {size(i.bytes, b.iec)}</dd></div>{/each}</dl></Fold>
        {/each}
      </Source>
    </section>
    <section class="card"><h2>Containers</h2>
      <Source panel={boxes} empty={!boxes.data?.rows.length} none="No containers reported." off="This is off. Turn on monitoring.docker in Settings." down="Docker is not answering. Check the /var/run/docker.sock mount.">
        {@const d = boxes.data}
        <p class="muted">{d.rows.length - d.bad.length} of {d.rows.length} running normally</p>
        {#if d.updates.length}<p class="muted">{plural(d.updates.length, "update")} available: {d.updates.join(", ")}</p>{/if}
        {#each d.bad as r (r.name)}{@render box(r)}{/each}
        <Fold label="Show {d.bad.length ? 'the others' : 'all'}">{#each good as r (r.name)}{@render box(r)}{/each}</Fold>
      </Source>
    </section>
  </div>
  <div>
    <section class="card"><h2>Disks</h2>
      {#if disks.data}
        {#each disks.data.disks as d (d.label)}
          <div class="fact">
            {#if d.missing}<div class="line"><strong>{d.label}</strong><span class="bad">Not reachable</span></div><p class="muted">{d.path}</p>
            {:else}<div class="line"><strong>{d.label}</strong><span class="nowrap">{size(d.free, disks.data.iec)} free</span></div><Bar pct={d.pct} tone={{ fail: "over", warn: "warn" }[d.tone] ?? ""} label="{d.label} full" />
              <p class="muted">{Math.round(d.pct)}% full, {size(d.used, disks.data.iec)} of {size(d.total, disks.data.iec)}{d.rate ? `. ${d.rate}` : ""}{d.eta ? `, full in ${d.eta}` : ""}</p>{/if}
          </div>
        {:else}<p class="muted">No disks are being watched. Add them under monitoring.disks in Settings.</p>{/each}
      {/if}<Wait panel={disks} height={260} />
      <Source panel={drives} empty={!drives.data?.rows.length} none="Scrutiny reports no drives yet." off="This is off. Turn on monitoring.smart in Settings." down="Scrutiny is not answering. Check monitoring.smart.url.">
        {#each drives.data.rows.filter((r) => r.tone !== "ok") as r (r.name + r.model)}{@render drive(r)}{/each}
        {#if well.length}<Fold label="{plural(well.length, 'drive')} healthy">{#each well as r (r.name + r.model)}{@render drive(r)}{/each}</Fold>{/if}
      </Source>
    </section>
    <section class="card"><h2>Computer</h2>
      <Source panel={server} height={190} off="This is off. Turn on monitoring.system in Settings." down="The server's own numbers could not be read. The log says why.">
        <dl>{#each server.data.rows as r (r.name)}<div><dt>{r.name}</dt><dd>{#if r.tone}<i class="dot {r.tone}"></i>{/if}{r.text}</dd></div>{/each}</dl>
        {#if server.data.cpu_model}<p class="muted small">{server.data.cpu_model}</p>{/if}
      </Source>
    </section>
    <section class="card"><h2>Past alerts</h2>
      <Fold label="Show the last 50" onopen={() => events.load()}>
        {#each events.data?.events ?? [] as e, i (i)}<div class="fact"><div class="line"><strong><i class="dot {e.tone}"></i>{e.label}</strong><span class="muted nowrap">{e.when}</span></div><p class="muted">{e.what}{e.detail ? `. ${e.detail}` : ""}</p></div>
        {:else}<p class="muted">{events.data ? "No alerts so far." : "Loading…"}</p>{/each}
      </Fold>
    </section>
  </div>
</div>

<style>.small { font-size: 13px; }</style>
