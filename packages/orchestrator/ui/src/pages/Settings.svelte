<script module>
  let draft = null; // what was typed and not saved, for whoever looks something up in between
</script>

<script>
  import { onMount } from "svelte";
  import { act, forget, keep, Panel, read, say, send, unsaved, useUnits, whenPulled } from "../lib/api.svelte.js";
  import Colours from "../lib/Colours.svelte";
  import Fold from "../lib/Fold.svelte";
  import Head from "../lib/Head.svelte";
  import Segments from "../lib/Segments.svelte";
  import { yaml } from "../lib/yaml.js";

  let { on } = $props();
  const help = new Panel("/ui/config-schema", 3600);
  let text = $state("");
  let saved = $state("");
  let error = $state("");
  let login = $state(false);
  let units = $state("");
  let ready = $state(false);
  let trouble = $state(false);
  let busy = $state(false);
  let back = $state();

  // not a Panel: those keep a copy on the device, and this file is not for that
  async function load() {
    try {
      const d = JSON.parse(await read("/config"));
      saved = d.raw;
      text = draft ?? d.raw;
      login = d.login;
      units = d.iec ? "iec" : "si";
      ready = true;
      trouble = false;
    } catch { trouble = !ready; }
  }
  onMount(load);
  $effect(() => on && whenPulled(() => draft === null && load()));
  $effect(() => { if (ready) { draft = text === saved ? null : text; unsaved.is = draft !== null; } });

  async function save() {
    busy = true;
    const sent = text;
    const r = await send("/config", { raw: sent });
    busy = false;
    if (!r) return;
    const d = await r.json().catch(() => ({ error: "No answer that makes sense. Try again." }));
    error = d.error ?? (r.ok ? "" : "That did not work.");
    if (error) return say("Not saved", true);
    saved = sent;
    say("Saved, and in use now");
  }
  async function out() {
    if (!(await act("/logout"))) return;
    forget();
    location.href = "/login";
  }
  function tab(e) {
    if (e.key !== "Tab" || e.shiftKey) return;
    e.preventDefault();
    e.target.setRangeText("  ", e.target.selectionStart, e.target.selectionEnd, "end");
    text = e.target.value;
  }
  const follow = (e) => { back.scrollTop = e.target.scrollTop; back.scrollLeft = e.target.scrollLeft; };
</script>

<Head title="Settings" text="People and limits are under Internet" back />

<section class="card"><h2>Colours</h2><Colours /></section>
<section class="card"><div class="head2"><h2>Sizes</h2>{#if ready}<Segments label="Sizes" bind:value={units} onpick={(u) => useUnits(u === "iec")} options={[["si", "GB"], ["iec", "GiB"]]} />{/if}</div>
  <p class="muted">Used everywhere in the app, on this device. 1 GiB is about 7% more than 1 GB.</p></section>
{#if error}<section class="card alert" role="alert"><h2>Not saved</h2><p>There is a mistake in the file, so the old settings are still in use.</p><pre class="why">{error}</pre></section>{/if}
<section class="card">
  <h2>Settings file</h2>
  <p class="muted">It is checked before it is saved. Keep passwords and keys as <code>$&#123;NAME&#125;</code>: the real values are read from the server and never written here.</p>
  {#if ready}
    <div class="editor"><pre bind:this={back} aria-hidden="true">{@html yaml(text)}{"\n"}</pre>
      <textarea bind:value={text} onscroll={follow} onkeydown={tab} spellcheck="false" aria-label="Settings file" autocomplete="off" autocapitalize="off"></textarea></div>
    <div class="btns"><button class="btn" disabled={busy || text === saved} onclick={save}>Save</button>{#if text !== saved}<button class="btn plain" onclick={() => { text = saved; error = ""; }}>Undo changes</button>{/if}</div>
  {:else if trouble}<p class="bad">The settings could not be loaded.</p>
  {:else}<div class="bone" style="height: 55vh"></div>{/if}
</section>
<section class="card">
  <h2>What each setting does</h2>
  <Fold label="Show every setting" onopen={() => help.load()}>
    {#each help.data?.sections ?? [] as s (s.name)}
      <Fold label={s.name}>{#if s.summary}<p class="muted">{s.summary}</p>{/if}
        {#each s.fields as f (f.name)}<div class="fact"><div class="line"><code>{f.name}</code><span class="muted">{f.type}</span></div>{#if f.default}<p>Default: <code>{f.default}</code></p>{/if}{#if f.help}<p class="muted">{f.help}</p>{/if}</div>{/each}</Fold>
    {/each}
  </Fold>
</section>
{#if login}<button class="btn plain out" onclick={out}>Sign out</button>{/if}

<style>
  .editor { position: relative; height: 55vh; margin-top: 12px; border-radius: 12px; overflow: hidden; background: var(--bg); }
  pre, textarea { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 12px; border: 0; overflow: auto; white-space: pre; tab-size: 2; font: 13px/1.5 ui-monospace, monospace; }
  .editor pre { overflow: hidden; pointer-events: none; }
  textarea { resize: none; background: none; color: transparent; caret-color: var(--fg); overscroll-behavior: contain; }
  .why { position: static; height: auto; padding: 10px 0 0; white-space: pre-wrap; }
  code { font-family: ui-monospace, monospace; font-size: .92em; overflow-wrap: anywhere; }
  pre :global(.k) { color: var(--accent); } pre :global(.c) { color: var(--muted); } pre :global(.n) { color: var(--warn); } pre :global(.s) { color: var(--ok); }
  .out { background: var(--card); }
</style>
