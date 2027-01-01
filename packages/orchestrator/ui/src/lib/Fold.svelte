<script>
  import { slide } from "svelte/transition";
  import { ms } from "./util.js";
  let { label, open = $bindable(false), onopen, children } = $props();
</script>

<button type="button" class="link" aria-expanded={open} onclick={() => { open = !open; if (open) onopen?.(); }}><i class:turn={open}>›</i>{label}</button>
{#if open}<div transition:slide={{ duration: ms(320) }}>{@render children()}</div>{/if}

<style>
  button { display: block; padding: 12px 0; margin: 0; text-align: left; }
  i { display: inline-block; width: 18px; font-style: normal; font-size: 20px; line-height: 1; transition: transform .3s var(--spring); transform-origin: 30% 55%; }
  .turn { transform: rotate(90deg); }
</style>
