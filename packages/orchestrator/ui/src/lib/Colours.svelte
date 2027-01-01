<script>
  // Each choice shows its own colours: page, card and accent.
  import { COLOURS, choose, colour } from "./colours.js";
  let tone = $state(colour());
</script>

<div class="colours" role="group" aria-label="Colours">
  {#each COLOURS as [id, name] (id)}
    <button type="button" data-colour={id} aria-pressed={tone === id} onclick={() => { tone = id; choose(id); }}><span><i></i></span>{name}</button>
  {/each}
</div>

<style>
  .colours { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px 8px; }
  .colours button { display: grid; justify-items: center; gap: 5px; padding: 0; border-radius: 14px; background: none; color: inherit; font-size: 12.5px; }
  .colours span { display: grid; place-items: end; width: 100%; height: 46px; padding: 8px; border-radius: 12px; background: linear-gradient(90deg, var(--bg) 50%, var(--card) 50%); box-shadow: inset 0 0 0 1px var(--track); }
  .colours i { width: 20px; height: 20px; border-radius: 50%; background: var(--accent); }
  .colours [aria-pressed="true"] span { box-shadow: 0 0 0 2.5px var(--accent); }
</style>
