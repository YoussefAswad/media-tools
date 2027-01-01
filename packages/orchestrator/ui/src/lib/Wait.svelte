<script>
  // What stands below a panel's content: its shape while it loads, and a word when it could not be read.
  import { net } from "./api.svelte.js";
  let { panel, height = 46 } = $props();
  const lost = $derived(panel.failed && net.ok); // without a connection the line on top says it for the whole page
</script>

{#if lost}
  <div class="line" role="status"><p class="bad">{panel.data ? `Could not be read again. This is ${panel.at ? `from ${panel.at}` : "from earlier"}.` : "This could not be read."}</p>
    <button class="link" onclick={() => panel.load()}>Try again</button></div>
{:else if !panel.data}<div class="bone" style:height="{height}px"></div>{/if}

<style>p { margin: 4px 0; font-size: 14px; } .link { flex: none; }</style>
