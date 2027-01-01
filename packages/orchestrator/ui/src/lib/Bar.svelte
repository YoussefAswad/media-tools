<script>
  let { pct, tone = "", label = "", thin = false, tick = null } = $props();
</script>

<div class="bar" class:thin role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin="0" aria-valuemax="100">
  <i class={tone} style:transform="scaleX({Math.min(100, pct) / 100})"></i>{#if tick}<b style:left="{tick}%" title="Their share ends here"></b>{/if}</div>

<style>
  b { position: absolute; top: 0; bottom: 0; width: 2px; background: var(--fg); }
  .bar { position: relative; height: 8px; margin: 8px 0; border-radius: 99px; overflow: hidden; background: var(--track); }
  .thin { height: 5px; margin: 6px 0; }
  i { display: block; height: 100%; background: var(--mark); transform-origin: left; transition: transform .8s var(--spring); }
  .neutral { background: var(--neutral); }
  .warn { background: var(--warn); }
  .over { background: var(--fail); }
  @starting-style { i { transform: scaleX(0) !important; } }
</style>
