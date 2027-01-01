<script>
  // What is known about a title beyond the row that was pressed: how much of it is here, what is
  // being downloaded, and its pages elsewhere. What the row already knew is there at once.
  import { onMount, untrack } from "svelte";
  import { fade } from "svelte/transition";
  import { act, read } from "./api.svelte.js";
  import Bar from "./Bar.svelte";
  import { opens, shuts } from "./room.js";
  import { open } from "./sheet.svelte.js";
  import Sites from "./Sites.svelte";
  import { appOf, ms, size } from "./util.js";

  let { about, ondone, only = false } = $props();
  const was = untrack(() => about);
  const at = was.at ?? (["sonarr", "radarr"].includes(appOf(was.picture)) ? was.picture.split("/").slice(2, 4).join("/") : null);
  // a movie that is being downloaded is not here: nothing to add
  const here = at && !was.known && !(at.startsWith("radarr") && was.downloads?.length);
  let more = $state.raw(null);
  let trouble = $state(!at);
  let busy = $state("");
  const downloads = $derived(more?.downloads ?? was.downloads ?? []);
  // a title's own links say more: they can lead to the episode
  const links = $derived(was.links?.length ? was.links : more?.links ?? []);

  async function load() {
    try { more = JSON.parse(await read(`/ui/title/${at}${was.number ? `?season=${was.number[0]}&episode=${was.number[1]}` : ""}`)); } catch { trouble = !more; }
  }
  onMount(() => { if (at) load(); });
  async function pause(d) {
    busy = d.hash;
    if (await act(`/queue/${d.hash}/stop`)) { await load(); ondone?.(); }
    busy = "";
  }
  const resume = (d) => open("confirm", {
    title: `Download ${d.title}?`, yes: "Download", run: async () => { if (await act(`/queue/${d.hash}/start`)) ondone?.(); },
    text: `It uses ${size(d.left, more?.iec)} of the internet plan${more?.plan ? `, which has ${more.plan} left` : ""}.`,
  });
</script>

{#if !only}
  {#if here}<p class="here">{#if more?.here}<span in:fade={{ duration: ms(180) }}><i class="dot" class:ok={more.here.all}></i>{more.here.text}</span>{:else if trouble || more}<span class="muted">Whether it is here could not be read.</span>{:else}&nbsp;{/if}</p>{/if}
  {#if downloads.length}
    <div class="scroll" in:opens={{ duration: 260 }} out:shuts={{ duration: 260 }}>
      {#each downloads as d (d.hash)}
        <div class="down">
          <div>{#if d.title !== was.title}<strong>{d.title}</strong>{/if}<p class="muted">{d.text}</p>{#if d.going || d.pct >= 1}<Bar pct={d.pct} label={d.title} thin />{/if}</div>
          {#if d.state === "paused"}<button class="btn" disabled={!more} onclick={() => resume(d)}>Resume</button>
          {:else if d.going}<button class="btn plain" disabled={!!busy} onclick={() => pause(d)}>Pause</button>{/if}
        </div>
      {/each}
    </div>
  {/if}
{/if}
{#if links.length}<Sites {links} />{:else if !trouble && !more}<div class="bone" style="height: 52px"></div>{/if}

<style>
  /* one line from the start, whatever the size of the text, so nothing moves when the words arrive */
  .here { margin: 0 0 12px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .down { display: flex; align-items: center; gap: 12px; padding: 6px 0; }
  .down > div { flex: 1; min-width: 0; }
  .down strong { font-weight: 500; overflow-wrap: anywhere; }
  .down p { margin: 1px 0 4px; font-size: 14px; }
  .scroll { margin-bottom: 14px; }
</style>
