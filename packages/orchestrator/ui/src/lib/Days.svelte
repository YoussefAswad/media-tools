<script>
  // Use per day or week. Press a bar to read it.
  import Fold from "./Fold.svelte";
  import { size } from "./util.js";
  let { chart, last = "", iec = false } = $props();
  let at = $state(null);
  const word = $derived(chart?.weekly ? "week" : "day");
</script>

{#if chart?.bars.length}
  <div class="days" role="group" aria-label="Use per {word}">
    {#each chart.bars as b, i (b.day)}
      <button type="button" aria-label="{b.day}: {size(b.bytes, iec)}" class:at={at === b.day} onclick={() => (at = b.day)} onpointerenter={() => (at = b.day)}><i class:over={b.over} style:height="{b.height}%" style:transition-delay="{i * 12}ms"></i></button>
    {/each}
  </div>
  <div class="line axis"><span>{chart.bars[0].day}</span>{#if chart.over_from}<span class="bad">over from {chart.over_from}</span>{/if}<span>{last || chart.bars.at(-1).day}</span></div>
  {@const read = chart.bars.find((b) => b.day === at)}
  <p class="muted">{read ? `${read.day}: ${size(read.bytes, iec)}` : `Most in a ${word}: ${size(chart.busiest.bytes, iec)}, ${chart.busiest.day}`}</p>
  <Fold label="Show as a list"><dl>{#each chart.bars.toReversed() as b (b.day)}<div><dt>{b.day}</dt><dd>{size(b.bytes, iec)}</dd></div>{/each}</dl></Fold>
{/if}

<style>
  .days { display: flex; height: 110px; margin-top: 14px; }
  button { flex: 1; display: flex; align-items: flex-end; height: 100%; padding: 0 1px; border-radius: 0; background: none; }
  i { width: 100%; min-height: 2px; border-radius: 4px 4px 0 0; background: var(--mark); transform-origin: bottom; transition: transform .5s var(--spring), opacity .2s; }
  @starting-style { i { transform: scaleY(0); } }
  .over { background: var(--fail); }
  .days:has(.at) button:not(.at) i { opacity: .5; }
  .axis { margin: 6px 0; font-size: 13px; color: var(--muted); }
</style>
