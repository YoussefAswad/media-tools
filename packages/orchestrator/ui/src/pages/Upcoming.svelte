<script>
  import { flip } from "svelte/animate";
  import { fade, fly } from "svelte/transition";
  import { keep, Panel } from "../lib/api.svelte.js";
  import Calendar from "../lib/Calendar.svelte";
  import Fold from "../lib/Fold.svelte";
  import Head from "../lib/Head.svelte";
  import Row from "../lib/Row.svelte";
  import Segments from "../lib/Segments.svelte";
  import { open } from "../lib/sheet.svelte.js";
  import { appOf, arrive, isCalm, ms } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on } = $props();
  const all = new Panel("/ui/upcoming", 600);
  const missing = new Panel("/ui/missing", 600);
  $effect(() => keep([all, missing], on));
  let app = $state("");
  const VIEW = "calendar"; // remembered on this device
  let by = $state(localStorage.getItem(VIEW) === "month" ? "month" : "week");
  let calendar = $state();
  let top = $state();

  const only = (rows) => (rows ?? []).filter((r) => !app || appOf(r.picture) === app);
  const undated = $derived(only(all.data?.undated));
  const said = $derived(undated.filter((r) => r.what));
  const rest = $derived(undated.filter((r) => !r.what));
  const out = $derived(only(missing.data?.rows));
  const away = (r) => `Out since ${r.when}${r.more ? `, and ${r.more} more` : ""}`;
  const details = (r, img, lines) => open("title", { title: r.title, picture: r.picture, banner: r.banner, links: r.links, downloads: r.downloads, known: !!r.state && appOf(r.picture) === "radarr", lines }, img);
  function find(day) {
    calendar.jump(day);
    top.closest(".page").scrollTo({ top: 0, behavior: isCalm() ? "auto" : "smooth" });
  }
</script>

<div bind:this={top}><Head title="Coming up" /></div>
<div class="filters">
  <Segments label="Kind" bind:value={app} options={[["", "All"], ["sonarr", "Episodes"], ["radarr", "Movies"]]} />
  <Segments label="Calendar" bind:value={by} onpick={(v) => localStorage.setItem(VIEW, v)} options={[["week", "Week"], ["month", "Month"]]} />
</div>

{#snippet list(rows)}
  {#each rows as r, i (r.title)}
    <div animate:flip={{ duration: ms(380) }} in:fly|global={arrive(i)} out:fade={{ duration: ms(140) }}>
      <Row picture={r.picture} title={r.title} side={r.away} text={r.when || r.what} big onside={r.day ? () => find(r.day) : null} sidename="Show {r.title} on the calendar"
        onopen={(img) => details(r, img, [r.when || r.what || "No date yet", r.away])} /></div>
  {:else}<p class="muted">Nothing has a date yet.</p>{/each}
{/snippet}
{#snippet gone(rows)}
  {#each rows as r, i (r.title)}
    <div animate:flip={{ duration: ms(380) }} in:fly|global={arrive(i)} out:fade={{ duration: ms(140) }}>
      <Row picture={r.picture} title={r.title} text={r.state} big onopen={(img) => details(r, img, [away(r), !r.downloads.length && r.state])}><p class="muted since">{away(r)}</p></Row></div>
  {/each}
{/snippet}

<div class="cols">
  <div>
    <section class="card"><Calendar bind:this={calendar} {app} {on} {by} /></section>
    {#if out.length || missing.failed}
      <section class="card"><h2>Out, but not here</h2>
        {@render gone(out.slice(0, 5))}
        {#if out.length > 5}<Fold label="{out.length - 5} more">{@render gone(out.slice(5))}</Fold>{/if}
        <Wait panel={missing} />
      </section>
    {/if}
  </div>
  <div>
    {#if all.data?.silence}<section class="card"><p class="bad">{all.data.silence}</p></section>{/if}
    <section class="card"><h2>With a date</h2>{#if all.data}{@render list(only(all.data.dated))}{/if}<Wait panel={all} height={520} /></section>
    {#if undated.length}
      <section class="card"><h2>No date yet</h2>
        {#if said.length}{@render list(said)}{/if}
        {#if rest.length}<Fold label="{rest.length} announced">{@render list(rest)}</Fold>{/if}
      </section>
    {/if}
  </div>
</div>

<style>
  .filters { justify-content: space-between; }
  .since { margin: 0; font-size: 14px; }
</style>
