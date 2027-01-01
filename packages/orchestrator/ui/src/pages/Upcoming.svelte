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
  import { appOf, arrive, ms } from "../lib/util.js";
  import Wait from "../lib/Wait.svelte";

  let { on } = $props();
  const all = new Panel("/ui/upcoming", 600);
  let app = $state("");
  $effect(() => keep([all], on));
  const only = (rows) => (rows ?? []).filter((r) => !app || appOf(r.picture) === app);
  const details = (r, img) => open("title", { title: r.title, picture: r.picture, banner: r.banner, links: r.links, lines: [r.when || r.what || "No date yet", r.away] }, img);
</script>

<Head title="Coming up" back />
<div class="tools"><Segments label="Kind" bind:value={app} options={[["", "All"], ["sonarr", "Episodes"], ["radarr", "Movies"]]} /></div>

<section class="card"><Calendar {app} {on} /></section>

{#snippet list(rows, empty)}
  {#each rows as r, i (r.title)}
    <div animate:flip={{ duration: ms(380) }} in:fly|global={arrive(i)} out:fade={{ duration: ms(140) }}>
      <Row picture={r.picture} title={r.title} side={r.away} text={r.when || r.what} big onopen={(img) => details(r, img)} /></div>
  {:else}<p class="muted">{empty}</p>{/each}
{/snippet}

{#if all.data}
  {#if all.data.silence}<section class="card"><p class="bad">{all.data.silence}</p></section>{/if}
  <section class="card"><h2>With a date</h2>{@render list(only(all.data.dated), "Nothing has a date yet.")}</section>
  {@const undated = only(all.data.undated)}
  {@const said = undated.filter((r) => r.what)}
  {@const rest = undated.filter((r) => !r.what)}
  {#if undated.length}
    <section class="card"><h2>No date yet</h2>
      {#if said.length}{@render list(said, "")}{/if}
      {#if rest.length}<Fold label="{rest.length} announced">{@render list(rest, "")}</Fold>{/if}
    </section>
  {/if}
{/if}
{#if all.failed || !all.data}<section class="card"><Wait panel={all} height={520} /></section>{/if}

<style>.tools { margin-bottom: 14px; }</style>
