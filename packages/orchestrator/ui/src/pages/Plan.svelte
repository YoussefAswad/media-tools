<script>
  // Behind the Internet page: who shares the plan, and when it renewed.
  import { keep, Panel } from "../lib/api.svelte.js";
  import Head from "../lib/Head.svelte";
  import { limits, renewals } from "../lib/plan.svelte.js";
  import Wait from "../lib/Wait.svelte";

  let { on } = $props();
  const setup = new Panel("/ui/net-setup", 600);
  const plan = new Panel("/ui/net-periods", 600);
  $effect(() => keep([setup, plan], on));
  const { who, pot, add } = limits(setup);
  const { now, earlier, change } = renewals(plan);
</script>

<Head title="People and renewals" back />

<div class="cols">
  <section class="card" id="people">
    <h2>People and limits</h2>
    {#if setup.data}
      <p class="muted">A limit only warns, it never cuts anyone off.</p>
      {#each setup.data.rows as r (r.key)}<button class="press" onclick={() => who(r)}><span class="line"><strong>{r.name}</strong><span class="nowrap">{r.size}</span></span>{#if r.too_close}<span class="muted">Close to the whole plan</span>{/if}</button>{/each}
      {#each setup.data.pots as r (r.key)}<button class="press" onclick={() => pot(r)}><span class="line"><strong>{r.name}, shared</strong><span class="nowrap">{r.size}</span></span>{#if r.default}<span class="muted">Everyone without a limit of their own</span>{/if}</button>{/each}
      <div class="btns"><button class="btn plain" onclick={add}>Add a person</button></div>
    {/if}
    <Wait panel={setup} height={260} />
  </section>

  <section class="card" id="plan">
    <h2>Renewals</h2>
    {#if plan.data}
      {#each plan.data.rows as p (p.id)}<button class="press" onclick={() => change(p)}><span class="line"><strong>{p.label}</strong><span class="nowrap">{p.size}</span></span>{#if p.note}<span class="muted">{p.note}</span>{/if}</button>{/each}
      <div class="btns"><button class="btn plain" onclick={now}>Renewed just now</button><button class="btn plain" onclick={earlier}>Renewed earlier</button></div>
      <p class="muted small">Many providers write GB but count GiB. If this app and your provider drift about 7% apart, switch the unit of the plan size.</p>
    {/if}
    <Wait panel={plan} height={160} />
  </section>
</div>

<style>
  .press { display: block; width: calc(100% + 16px); margin: 0 -8px; padding: 9px 8px; border-radius: 12px; background: none; color: inherit; text-align: left; transition: background .25s; }
  .press:active { background: var(--raise); transition: none; }
  .press > .muted { font-size: 14px; }
  strong { font-weight: 500; overflow-wrap: anywhere; }
  p.small { margin-top: 12px; font-size: 14px; }
</style>
