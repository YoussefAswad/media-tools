<script>
  // What is read from elsewhere can be switched off, not read yet, silent or empty.
  import Wait from "./Wait.svelte";
  let { panel, off, down, none = "", empty = false, height = 120, children } = $props();
  const d = $derived(panel.data);
</script>

{#if !d}
{:else if !d.enabled}<p class="muted">{off}</p>
{:else if d.status === null}<p class="muted">Reading it for the first time…</p>
{:else if d.status === false}<p class="bad">{down}</p>
{:else if empty}<p class="muted">{none}</p>
{:else}{@render children()}{/if}
<Wait {panel} {height} />
