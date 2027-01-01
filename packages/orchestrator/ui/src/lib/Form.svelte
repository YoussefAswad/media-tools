<script>
  // The fields of a form in the sheet. `send` gets the values and says whether they were taken.
  import { untrack } from "svelte";
  import { close, open } from "./sheet.svelte.js";
  let { about } = $props();
  const fields = untrack(() => about.fields);
  let values = $state(Object.fromEntries(fields.flatMap((f) => (f.type === "size" ? [["limit", f.value], ["limit_unit", f.unit]] : [[f.name, f.value ?? ""]]))));
  let busy = $state(false);
  async function submit(e) {
    e.preventDefault();
    busy = true;
    if (await about.send({ ...values })) close();
    busy = false;
  }
</script>

<form class="scroll" onsubmit={submit}>
  {#each fields as f (f.name)}
    {#if f.type === "size"}
      <label>{f.label}<span class="pair"><input inputmode="decimal" placeholder="No limit" bind:value={values.limit} />
        <select aria-label="Unit" bind:value={values.limit_unit}>{#each f.units as u (u)}<option>{u}</option>{/each}</select></span></label>
    {:else if f.type === "check"}
      <label class="check"><input type="checkbox" onchange={(e) => (values[f.name] = e.target.checked ? "1" : "")} />{f.label}</label>
    {:else if f.options}
      <label>{f.label}<select bind:value={values[f.name]}>{#each f.options as [id, text] (id)}<option value={id}>{text}</option>{/each}</select></label>
    {:else}
      <label class:half={f.half}>{f.label}<input type={f.type ?? "text"} required={f.required} max={f.max} maxlength={f.maxlength} placeholder={f.placeholder} list={f.hints && "hints"} autocomplete="off" bind:value={values[f.name]} /></label>
      {#if f.hints}<datalist id="hints">{#each f.hints as h (h)}<option value={h}></option>{/each}</datalist>{/if}
    {/if}
  {/each}
  {#if about.hint}<p class="muted">{about.hint}</p>{/if}
  <button class="btn" disabled={busy}>{about.yes}</button>
  {#if about.remove}<button type="button" class="btn plain bad" onclick={() => open("confirm", about.remove)}>{about.remove.label}</button>{/if}
</form>

<style>
  form { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; padding: 2px 2px 0; }
  form > * { grid-column: 1 / -1; }
  form > .half { grid-column: auto; }
  label { display: grid; gap: 5px; min-width: 0; color: var(--muted); font-size: 14px; }
  .pair { display: grid; grid-template-columns: 1fr auto; gap: 8px; }
  .check { display: flex; align-items: center; gap: 10px; color: var(--fg); min-height: 40px; }
  p { margin: 0; font-size: 14px; }
</style>
