<script>
  import { flip } from "svelte/animate";
  import { fade, fly, slide } from "svelte/transition";
  import { act, keep, Panel } from "../lib/api.svelte.js";
  import Bar from "../lib/Bar.svelte";
  import Icon from "../lib/Icon.svelte";
  import Row from "../lib/Row.svelte";
  import { finding, open } from "../lib/sheet.svelte.js";
  import { arrive, ms, size } from "../lib/util.js";
  import Worker from "../lib/Worker.svelte";
  import Wait from "../lib/Wait.svelte";

  let { on, apps, changed } = $props();
  const worker = new Panel("/ui/ov-state", 4);
  const attention = new Panel("/ui/ov-attention", 15);
  const working = new Panel("/ui/ov-now", 3);
  const downloading = new Panel("/ui/ov-downloading", 10);
  const coming = new Panel("/ui/ov-upcoming", 600);
  const recent = new Panel("/ui/ov-recent", 10);
  const watching = new Panel("/ui/ov-watching", 10);
  const internet = new Panel("/ui/ov-internet", 60);
  const server = new Panel("/ui/ov-server", 30);
  $effect(() => { changed; return keep([worker, attention, working, downloading, coming, recent, watching, apps, internet, server], on); });

  const title = (r, img) => open("title", { title: r.title, picture: r.picture, banner: r.banner, links: r.links, downloads: r.downloads, lines: [r.when, r.away] }, img);
  const job = (r, img) => open("job", { id: r.id, title: r.label, picture: r.picture, text: r.text }, img);
  const seen = (r, img) => open("title", { title: r.w.title, picture: r.w.picture, at: r.w.at, number: r.w.number, downloads: r.downloads, known: r.w.at.startsWith("radarr"),
    lines: [[r.w.who, r.w.device].filter(Boolean).join(" on "), [r.w.paused && "Paused", r.w.left_s && `${r.left} left`, r.w.converting && "converted while playing"].filter(Boolean).join(", ")] }, img);
  const retry = async (id) => { if (await act(`/jobs/${id}/retry`)) { attention.load(); working.load(); } };
  const first = $derived(coming.data?.rows[0]);
  const v = $derived(internet.data?.v);
  const wrong = $derived(server.data?.rows.filter((r) => r.tone !== "ok") ?? []);
  const fullest = $derived(server.data?.rows.reduce((most, r) => (r.pct > (most?.pct ?? -1) ? r : most), null));
  let banner = $state();
</script>

<Worker panel={worker} title="Overview" quiet><a class="btn plain round" href="/config" aria-label="Settings"><Icon name="settings" /></a></Worker>

{#if attention.data?.items.length}
  <section class="card alert" transition:slide={{ duration: ms(300) }}>
    <h2>{attention.data.items.length === 1 ? "1 thing needs" : `${attention.data.items.length} things need`} attention</h2>
    {#each attention.data.items as i (i.title)}
      <div class="item" animate:flip={{ duration: ms(300) }} out:fade={{ duration: ms(200) }}>
        <strong>{i.title}</strong>{#if i.text}<p>{i.text}</p>{/if}
        <div class="btns">{#if i.retry}<button class="btn" onclick={() => retry(i.retry)}>Try again</button>{/if}
          {#each i.links as [href, text] (text)}<a class="btn plain" {href}>{text}</a>{/each}</div>
      </div>
    {/each}
  </section>
{/if}

<div class="cols">
  <div>
    <section class="card" style:order="1">
      <div class="head2"><h2>Working on now</h2><a class="link" href="/jobs">All</a></div>
      {#if working.data}
        {#each working.data.running as j (j.id)}
          <div transition:slide={{ duration: ms(300) }}>
            <Row picture={j.picture} title={j.label} text={[j.step, j.note].filter(Boolean).join(", ")} big onopen={(img) => job(j, img)}>
              {#if j.progress != null}<Bar pct={j.progress} label={j.label} thin />{/if}
            </Row>
          </div>
        {:else}<p class="muted">{working.data.paused ? "Processing is paused." : working.data.waiting.length ? "Nothing running right now." : "Nothing to do. New downloads start here on their own."}</p>{/each}
        {#if working.data.waiting.length}<p class="muted">Next: {working.data.waiting.join(", then ")}{working.data.more > 0 ? `, and ${working.data.more} more` : ""}</p>{/if}
      {/if}<Wait panel={working} height={46} />
      {#each downloading.data?.running ?? [] as d (d.hash)}
        {@const picture = d.item_id && `/picture/${d.app}/${d.item_id}/poster`}
        <div transition:slide={{ duration: ms(300) }}><Row {picture} title={d.title} side="{Math.round(d.pct)}%" onopen={(img) => open("title", { title: d.title, picture, downloads: downloading.data.briefs[`${d.app}/${d.item_id}`] }, img)}><Bar pct={d.pct} label={d.title} thin /></Row></div>
      {/each}
      {#if downloading.data && !downloading.data.running.length}<p class="muted">Nothing is downloading{downloading.data.paused ? `, ${downloading.data.paused} paused` : ""}.</p>{/if}
    </section>

    <section class="card" style:order="4">
      <div class="head2"><h2>Coming up</h2><a class="link" href="/upcoming">All</a></div>
      {#if coming.data}
        {#if coming.data.silence}<p class="bad">{coming.data.silence}</p>{/if}
        {#if first}
          <button class="banner" onclick={() => title(first, banner)} aria-label="Details of {first.title}">
            <img class="wide" bind:this={banner} src={first.banner} alt="" /><span><strong>{first.title}</strong>{first.when}, {first.away}</span></button>
          {#each coming.data.rows.slice(1) as r, i (r.title)}
            <div in:fly|global={arrive(i)}><Row picture={r.picture} title={r.title} side={r.away} text={r.when} big onopen={(img) => title(r, img)} /></div>
          {/each}
        {:else if !coming.data.silence}<p class="muted">Nothing has a date yet.</p>{/if}
      {/if}<Wait panel={coming} height={320} />
    </section>

    <section class="card" style:order="7">
      <div class="head2"><h2>Recently processed</h2><a class="link" href="/jobs">All</a></div>
      {#if recent.data}
        {#each recent.data.rows as r, i (r.id ?? r.label)}
          <div animate:flip={{ duration: ms(380) }} in:fly|global={arrive(i)} out:fade={{ duration: ms(160) }}>
            <Row picture={r.picture} title={r.label} side={r.when} text={r.text} bad={r.failed} href={r.many ? finding("/jobs", r.label) : null} onopen={r.id && !r.many ? (img) => job(r, img) : null} /></div>
        {:else}<p class="muted">Nothing processed yet.</p>{/each}
      {/if}<Wait panel={recent} height={220} />
    </section>
  </div>
  <div>
    {#if watching.data?.rows.length}
      <section class="card" style:order="2" transition:slide={{ duration: ms(300) }}>
        <h2>Watching now</h2>
        {#each watching.data.rows as r (r.w.who + r.w.device + r.w.title)}
          <Row picture={r.w.picture} title={r.w.title} side={r.w.paused ? "Paused" : r.w.left_s ? `${r.left} left` : ""} text={[r.w.who, r.w.device].filter(Boolean).join(" on ")} big onopen={r.w.at ? (img) => seen(r, img) : null}><Bar pct={r.w.pct} label={r.w.title} thin /></Row>
        {/each}
      </section>
    {/if}
    <section class="card" style:order="3">
      <div class="head2"><h2>Internet</h2><a class="link" href="/internet">All</a></div>
      {#if v}
        {#if v.limit}
          <p class="big" class:bad={v.left < 0}>{size(v.left, internet.data.iec)} <small>{v.left >= 0 ? "left" : "over the plan"}</small></p>
          <Bar pct={v.pct} tone={v.tone === "ok" ? "" : v.tone} label="Plan used" />
          <p class="muted">{size(v.used, internet.data.iec)} of {size(v.limit, internet.data.iec)} used{v.days_left != null ? `. At this rate it lasts ${v.days_left < 1 ? "less than a day" : Math.round(v.days_left) === 1 ? "about 1 day" : `about ${Math.round(v.days_left)} days`}` : ""}.</p>
        {:else}<p class="big">{size(v.used, internet.data.iec)} <small>used</small></p>{/if}
      {/if}<Wait panel={internet} height={260} />
    </section>
    <section class="card" style:order="5">
      <div class="head2"><h2>Server</h2><a class="link" href="/monitoring">All</a></div>
      {#if server.data}
        {#if !wrong.length}<p><i class="dot ok"></i>Everything is fine</p>
        {:else}<dl>{#each wrong as r (r.name)}<div><dt>{r.name}</dt><dd><i class="dot {r.tone}"></i>{r.text}</dd></div>{/each}</dl>{/if}
        {#if fullest}<p class="muted">Fullest disk: {fullest.name}, {fullest.text}</p>{/if}
      {/if}<Wait panel={server} height={200} />
    </section>
    {#if apps.data?.rows.length}
      <section class="card" style:order="6">
        <h2>Apps</h2>
        <div class="apps">
          {#each apps.data.rows as a (a.name)}
            <a href={a.url} target="_blank" rel="noopener"><picture>{#if a.dark}<source media="(prefers-color-scheme: dark)" srcset="/app-icon/{a.icon}-dark.png" />{/if}{#if a.icon}<img src="/app-icon/{a.icon}.png" alt="" />{/if}</picture>{a.name}{#if a.tone}<i class="dot {a.tone}" role="img" aria-label={a.state}></i>{/if}</a>
          {/each}
        </div>
      </section>
    {/if}
  </div>
</div>

<style>
  .cols { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 0 12px; align-items: start; }
  /* on a phone the two columns become one, in the order of what is looked at most */
  @media (max-width: 860px) { .cols { display: flex; flex-direction: column; align-items: stretch; gap: 0; } .cols > div { display: contents; } }
  .item + .item { margin-top: 16px; }
  .item p { margin: 2px 0 0; }
  .btns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .banner { position: relative; display: block; width: 100%; padding: 0; margin-bottom: 8px; aspect-ratio: 2 / 1; overflow: hidden; border-radius: 12px; background: var(--track); color: #fff; text-align: left; transition: transform .25s var(--spring); }
  .banner:active { transform: scale(.975); }
  .banner img { width: 100%; height: 100%; object-fit: cover; display: block; border-radius: 12px; }
  .banner span { position: absolute; inset: auto 0 0; display: grid; padding: 56px 14px 12px; font-size: 14px; background: linear-gradient(transparent, rgba(0, 0, 0, .9)); }
  .banner strong { font-size: 17px; font-weight: 700; line-height: 1.3; }
  .apps { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px 6px; }
  .apps a { position: relative; display: grid; justify-items: center; gap: 6px; color: var(--fg); font-size: 12.5px; text-decoration: none; transition: transform .2s var(--spring); }
  .apps a:active { transform: scale(.9); }
  .apps picture { display: grid; place-items: center; width: 50px; height: 50px; border-radius: 14px; background: var(--raise); }
  .apps img { width: 30px; height: 30px; object-fit: contain; }
  .apps .dot { position: absolute; top: -2px; left: calc(50% + 17px); width: 12px; height: 12px; margin: 0; border: 2px solid var(--card); }
  .big { font-size: 28px; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; }
  .big small { font-size: 15px; font-weight: 500; }
</style>
