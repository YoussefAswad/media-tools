<script>
  // A title with its poster. Pressing it opens the details, and the poster goes along.
  let { picture, title, side = "", text = "", bad = false, big = false, dot = false, onopen = null, href = null, onside = null, sidename = "", children = null, before = null, after = null } = $props();
  let img = $state();
</script>

<div class="row" class:big>
  {#if onopen}<button class="open" aria-label="Details of {title}" onclick={() => onopen(img)}></button>{/if}
  {#if href}<a class="open" {href} aria-label="All about {title}"></a>{/if}
  {@render before?.()}
  {#if picture}<img bind:this={img} class="poster" src={picture} alt="" decoding="async" />{/if}
  <div class="grow">
    <div class="line"><strong>{title}</strong>{#if side}{#if onside}<button class="side" aria-label={sidename} onclick={onside}>{side}</button>{:else}<span class="side">{side}</span>{/if}{/if}</div>
    {#if text}<p class:bad>{#if dot}<i class="dot ok"></i>{/if}{text}</p>{/if}
    {@render children?.()}
  </div>
  {@render after?.()}
</div>

<style>
  .row { position: relative; display: flex; align-items: center; gap: 12px; padding: 7px 0; }
  .open { position: absolute; inset: 0 -8px; background: none; border-radius: 14px; transition: background .25s; }
  .open:active { background: var(--raise); transition: none; }
  .row :global(.btn) { position: relative; flex: none; }
  .poster { width: 40px; height: 60px; flex: none; object-fit: cover; border-radius: 7px; background: var(--track); pointer-events: none; }
  .big .poster { width: 48px; height: 72px; border-radius: 8px; }
  .poster, .grow { position: relative; }
  .grow { flex: 1; min-width: 0; pointer-events: none; }
  .grow :global(button), .grow :global(a) { pointer-events: auto; }
  strong { font-weight: 500; overflow-wrap: anywhere; }
  button.side { padding: 10px 0 10px 14px; margin: -10px 0; background: none; color: var(--accent) !important; }
  .side { color: var(--muted); white-space: nowrap; font-size: 13.5px; }
  p { margin: 1px 0 0; color: var(--muted); font-size: 14px; }
</style>
