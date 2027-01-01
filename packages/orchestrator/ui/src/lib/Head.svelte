<script>
  // The top of a page: its name, and the way back when it slid in over another.
  import Icon from "./Icon.svelte";
  let { title, text = "", back = false } = $props();
</script>

<header>
  {#if back}<button class="btn plain round" aria-label="Back" onclick={() => history.back()}><Icon name="left" /></button>{/if}
  <div><h1>{title}</h1>{#if text}<p>{text}</p>{/if}</div>
</header>

<style>
  header { justify-content: flex-start; gap: 12px; }
  .btn { flex: none; }
</style>
