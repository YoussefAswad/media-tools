<script>
  // Pull a page down at its top to read it again. The browser's own way reloads the whole app.
  import { refresh } from "./api.svelte.js";
  import Icon from "./Icon.svelte";
  import { ms } from "./util.js";

  let { off } = $props();
  const FAR = 64; // let go below this, and it refreshes
  let dot = $state();
  let held = $state(false);
  let busy = $state(false);
  let from = null;
  let pull = 0;

  function put(px) {
    pull = px;
    // written straight to the element, as the swipe between pages does
    dot.style.transform = `translateY(${px}px) rotate(${px * 3}deg)`;
    dot.style.opacity = Math.min(1, px / 40);
  }
  function start(e) {
    const page = e.target.closest?.(".page");
    const more = from && e.touches.length > 1;
    if (more) return drop();
    if (off || busy || !page || page.scrollTop > 0 || e.target.closest("textarea, input, select")) return;
    from = { page, x: e.touches[0].clientX, y: e.touches[0].clientY };
  }
  function move(e) {
    if (!from) return;
    const x = e.touches[0].clientX - from.x, y = e.touches[0].clientY - from.y;
    if (!held) {
      if (Math.abs(x) > 8 && Math.abs(x) > y) return (from = null); // on its way to the next page
      if (y < -4 || from.page.scrollTop > 0) return (from = null);
      if (y < 10) return;
      held = true;
    }
    put(Math.max(0, Math.min(96, (y - 10) * 0.5)));
  }
  function drop() { from = null; held = false; put(0); }
  async function end() {
    if (!from) return;
    if (!held || pull < FAR) return drop();
    from = null;
    held = false;
    busy = true;
    put(FAR);
    // long enough to be seen, when the answer is there at once
    await Promise.allSettled([refresh(), new Promise((r) => setTimeout(r, ms(600)))]);
    busy = false;
    put(0);
  }
</script>

<svelte:window ontouchstart={start} ontouchmove={move} ontouchend={end} ontouchcancel={() => from && drop()} />
<div class="pull" class:held class:busy bind:this={dot} role="status" aria-label={busy ? "Refreshing" : undefined}><Icon name="again" /></div>

<style>
  .pull { position: fixed; z-index: 20; top: calc(-48px + env(safe-area-inset-top)); left: calc(50% - 21px); width: 42px; height: 42px; display: grid; place-items: center; opacity: 0; pointer-events: none;
    border-radius: 99px; background: var(--raise); color: var(--accent); box-shadow: 0 4px 14px rgba(0, 0, 0, .3); will-change: transform, opacity; transition: transform .35s var(--spring), opacity .25s; }
  .held { transition: none; }
  .busy :global(svg) { animation: turn .8s linear infinite; }
  @keyframes turn { to { transform: rotate(1turn); } }
</style>
