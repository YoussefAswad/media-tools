<script>
  // Whether files are being processed, and the switch for it. It changes the moment it is pressed.
  import { act } from "./api.svelte.js";
  import { open } from "./sheet.svelte.js";
  let { panel, title, quiet = false, children = null } = $props();
  let wish = $state(null);
  const d = $derived(panel.data);
  const paused = $derived(wish ?? d?.paused);

  async function set(to) {
    wish = to;
    if (await act(to ? "/worker/pause" : "/worker/resume")) await panel.load();
    wish = null;
  }
  const ask = () => open("confirm", {
    title: "Pause processing?", text: "The current file finishes, and nothing new starts until you resume.",
    yes: "Pause", run: () => set(true),
  });
</script>

<header>
  <div><h1>{title}</h1>
    <p>{#if d}{paused ? (d.running ? "Paused, finishing the current file" : "Paused") : d.running ? "Working" : "Idle"}{d.waiting ? `, ${d.waiting} waiting` : ""}{:else}&nbsp;{/if}</p></div>
  <span>{@render children?.()}{#if d && (!quiet || paused || d.running || d.waiting)}
    <button class="btn" class:plain={!paused} onclick={() => (paused ? set(false) : ask())}>{paused ? "Resume processing" : "Pause processing"}</button>
  {/if}</span>
</header>

<style>span { display: flex; gap: 8px; }</style>
