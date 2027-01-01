<script>
  // Choices in a row, with a thumb that slides to the chosen one.
  let { options, value = $bindable(), label, onpick } = $props();
  let box = $state();
  let thumb = $state({ x: 0, w: 0 });

  function place() {
    const b = box?.querySelector("[aria-pressed=true]");
    if (b) thumb = { x: b.offsetLeft, w: b.offsetWidth };
  }
  $effect(() => {
    value;
    place();
    document.fonts.ready.then(place); // the widths change when the font arrives
  });
</script>

<svelte:window onresize={place} />
<div class="seg" role="group" aria-label={label} bind:this={box}>
  <i style:transform="translateX({thumb.x}px)" style:width="{thumb.w}px"></i>
  {#each options as [id, text] (id)}
    <button type="button" aria-pressed={value === id} onclick={() => { value = id; onpick?.(id); }}>{text}</button>
  {/each}
</div>

<style>
  .seg { position: relative; display: inline-flex; background: var(--card); border-radius: 99px; padding: 3px; }
  :global(.card) .seg { background: var(--raise); }
  i { position: absolute; left: 0; top: 3px; bottom: 3px; border-radius: 99px; background: var(--tint); transition: transform .32s var(--spring), width .32s var(--spring); }
  button { position: relative; min-height: 36px; padding: 0 14px; background: none; color: var(--muted); font-weight: 500; font-size: 14px; transition: color .2s; }
  button[aria-pressed="true"] { color: var(--accent); }
</style>
