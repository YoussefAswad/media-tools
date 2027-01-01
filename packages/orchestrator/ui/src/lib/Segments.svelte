<script>
  // Choices in a row, with a thumb that slides to the chosen one.
  import { ms, SPRING } from "./util.js";
  let { options, value = $bindable(), label, onpick } = $props();
  let box = $state();
  let thumb = $state();
  let x = 0, w = 0;

  /** The thumb gets its place and size at once; the way there is only moved and stretched. */
  function place(slowly) {
    const b = box?.querySelector("[aria-pressed=true]");
    if (!b || (b.offsetLeft === x && b.offsetWidth === w)) return;
    const from = `translateX(${x}px) scaleX(${w / b.offsetWidth})`, seen = w;
    [x, w] = [b.offsetLeft, b.offsetWidth];
    thumb.style.width = `${w}px`;
    thumb.style.transform = `translateX(${x}px)`;
    if (slowly && seen) thumb.animate([{ transform: from }, { transform: `translateX(${x}px)` }], { duration: ms(320), easing: SPRING });
  }
  $effect(() => {
    value;
    place(true);
    document.fonts.ready.then(() => place(false)); // the widths change when the font arrives
  });
</script>

<svelte:window onresize={() => place(false)} />
<div class="seg" role="group" aria-label={label} bind:this={box}>
  <i bind:this={thumb}></i>
  {#each options as [id, text] (id)}
    <button type="button" aria-pressed={value === id} onclick={() => { value = id; onpick?.(id); }}>{text}</button>
  {/each}
</div>

<style>
  .seg { position: relative; display: inline-flex; background: var(--card); border-radius: 99px; padding: 3px; }
  :global(.card) .seg { background: var(--raise); }
  i { position: absolute; left: 0; top: 3px; bottom: 3px; border-radius: 99px; background: var(--tint); transform-origin: left; }
  button { position: relative; min-height: 36px; padding: 0 14px; background: none; color: var(--muted); font-weight: 500; font-size: 14px; transition: color .2s; }
  button[aria-pressed="true"] { color: var(--accent); }
</style>
