<script>
  // Five pages side by side in one row. A finger moves between them, and the bar follows along.
  // The others slide in over them from the side.
  import { onMount, untrack } from "svelte";
  import { fly } from "svelte/transition";
  import { moving, net, note, Panel } from "./lib/api.svelte.js";
  import Icon from "./lib/Icon.svelte";
  import { open, PAGES, shown, surface, visit, visited, wentOn } from "./lib/sheet.svelte.js";
  import Pull from "./lib/Pull.svelte";
  import Sheet from "./lib/Sheet.svelte";
  import { isCalm, ms, SPRING } from "./lib/util.js";
  import Activity from "./pages/Activity.svelte";
  import Downloads from "./pages/Downloads.svelte";
  import Internet from "./pages/Internet.svelte";
  import Library from "./pages/Library.svelte";
  import Overview from "./pages/Overview.svelte";
  import Plan from "./pages/Plan.svelte";
  import Settings from "./pages/Settings.svelte";
  import System from "./pages/System.svelte";
  import Upcoming from "./pages/Upcoming.svelte";

  const TABS = [["overview", "Overview", Overview, "/"], ["activity", "Activity", Activity, "/jobs"], ["upcoming", "Coming up", Upcoming, "/upcoming"], ["internet", "Internet", Internet, "/internet"], ["system", "System", System, "/monitoring"]];
  const OVER = { library: Library, settings: Settings, downloads: Downloads, plan: Plan };
  const apps = new Panel("/ui/ov-apps", 60);
  let row = $state();
  const jobIn = (path) => path.match(/^\/jobs\/([^/]+)$/)?.[1];
  const asked = jobIn(location.pathname); // a link in a notification leads to one job
  const first = Math.max(0, TABS.findIndex((t) => t[3] === (history.state?.page ? history.state.tab : asked ? "/jobs" : location.pathname)));
  let active = $state(first); // the tab that is lit
  let settled = $state(first); // the page that came to rest: only then does it start to work
  let pill = $state();
  const now = $derived(shown());
  const over = $derived(visited());
  const stack = $derived(over ? [over] : []); // kept by {#each} as it was, while it leaves
  let aim = $state.raw(location.hash ? { tab: first, at: location.hash.slice(1) } : null); // the part of a page a link leads to
  let changed = $state(0); // something was done in the sheet, so the lists ask again

  onMount(() => { row.scrollLeft = first * row.clientWidth; scrolled(); if (asked) { rest(); open("job", { id: asked }); } });
  const width = () => row?.clientWidth || 1;
  let settle;
  function scrolled() {
    const at = row.scrollLeft / width();
    moving(160);
    // written straight to the element: a CSS scroll timeline here halves the frame rate of the swipe
    pill.style.transform = `translateX(${at * 100}%)`;
    if (Math.round(at) !== active) active = Math.round(at);
    clearTimeout(settle);
    if (sliding) return; // go() settles when the slide is over
    settle = setTimeout(rest, 140);
  }
  function rest() {
    settled = active;
    if (!history.state?.sheet && !history.state?.page) history.replaceState(null, "", TABS[active][3]);
  }
  let sliding = false;
  /** To another tab. Not the browser's smooth scrolling, which Firefox can run between the page's own
      work: the row jumps, and the two pages are animated into place by the graphics chip. Each is
      as large as the screen, because Firefox keeps anything much larger off that chip. */
  async function go(i) {
    if (over) {
      // the page on top slides away, and the chosen one is already there
      if (i !== active) pill.animate([{ transform: `translateX(${active * 100}%)` }, { transform: `translateX(${i * 100}%)` }], { duration: ms(360), easing: SPRING });
      row.scrollLeft = i * width();
      active = i;
      return surface();
    }
    if (i === active) return row.children[i].scrollTo({ top: 0, behavior: isCalm() ? "auto" : "smooth" });
    if (sliding) return;
    sliding = true;
    moving(ms(360));
    const w = width(), was = Math.round(row.scrollLeft / w), dir = Math.sign(i - was), away = (i - was) * w;
    const how = { duration: ms(360), easing: SPRING };
    const x = (px) => ({ transform: `translateX(${px}px)` });
    // moved pages would count as out of place, and snapping would pull the row back
    row.style.scrollSnapType = "none";
    row.scrollLeft = i * w;
    const between = [...row.children].filter((_, n) => n !== i && n !== was);
    between.forEach((s) => (s.style.visibility = "hidden"));
    const moves = [
      row.children[i].animate([x(dir * w), x(0)], how),
      row.children[was].animate([x(away), x(away - dir * w)], how),
      pill.animate([{ transform: `translateX(${was * 100}%)` }, { transform: `translateX(${i * 100}%)` }], how),
    ];
    await Promise.allSettled(moves.map((m) => m.finished));
    between.forEach((s) => (s.style.visibility = ""));
    row.style.scrollSnapType = "";
    sliding = false;
    active = i;
    rest();
  }
  $effect(() => { if (!over) untrack(rest); });
  const come = () => { moving(ms(400)); const from = wentOn() ? 100 : -25; return { duration: ms(400), easing: (t) => 1 - (1 - t) ** 4, css: (_, u) => `transform: translateX(${from * u}%)` }; };
  const part = () => { moving(ms(360)); const to = wentOn() ? -25 : 100; return { duration: ms(360), easing: (t) => t ** 4, css: (_, u) => `transform: translateX(${to * u}%)` }; };

  // links inside the app, the server's too, slide to their page instead of loading it
  function follow(e) {
    const a = e.target.closest?.('a[href^="/"]');
    if (!a || a.target || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const { pathname, hash } = new URL(a.href);
    const id = Object.keys(PAGES).find((p) => PAGES[p] === pathname);
    const job = jobIn(pathname), tab = TABS.findIndex((t) => t[3] === pathname);
    if (id) {
      aim = hash ? { page: id, at: hash.slice(1) } : null;
      visit(id);
    }
    else if (job) open("job", { id: job });
    else if (tab >= 0) {
      if (hash) aim = { tab, at: hash.slice(1) };
      if (tab !== active || over) go(tab);
    }
    else return;
    e.preventDefault();
  }
</script>

<svelte:window onresize={() => (row.scrollLeft = active * width())} onclick={follow} onkeydown={(e) => e.key === "Escape" && over && !now && history.back()} />

<div class="pages" bind:this={row} onscroll={scrolled} inert={!!now || !!over}>
  {#each TABS as [id, name, Page], i (id)}
    <section class="page" aria-label={name} inert={i !== settled}>
      <main><Page on={i === settled && !over} {apps} {changed} aim={aim?.tab === i ? aim : null} /></main>
    </section>
  {/each}
</div>

{#each stack as p (p.id)}
  {@const Page = OVER[p.id]}
  <section class="page over" in:come out:part style:z-index={p.depth} inert={!!now || p !== over}>
    <main><Page on={p === over} aim={aim?.page === p.id ? aim : null} /></main>
  </section>
{/each}

<nav aria-label="Main" inert={!!now}>
  <i bind:this={pill}></i>
  {#each TABS as [id, name], i (id)}
    <button aria-current={i === active ? "page" : undefined} onclick={() => go(i)}><Icon name={id} />{name}</button>
  {/each}
</nav>

<Pull off={!!now} />

{#if !net.ok}<p class="off" transition:fly={{ y: -50, duration: ms(300) }}>Not connected. This is how things were last time.</p>{/if}
<div role="status">{#if note.text}<p class="note" class:bad={note.bad} transition:fly={{ y: 40, duration: ms(260) }}>{note.text}</p>{/if}</div>

{#if now}
  {#key now}<Sheet it={now} ondone={() => changed++} />{/key}
{/if}

<style>
  .pages { display: flex; height: 100%; overflow: auto hidden; scroll-snap-type: x mandatory; scrollbar-width: none; overscroll-behavior: none; }
  section { flex: 0 0 100%; height: 100%; overflow: hidden auto; scroll-snap-align: start; scroll-snap-stop: always; overscroll-behavior-y: none; contain: strict; }
  .over { position: fixed; inset: 0; background: var(--bg); will-change: transform; }
  main { max-width: 1100px; margin: 0 auto; padding: calc(22px + env(safe-area-inset-top)) 12px calc(110px + env(safe-area-inset-bottom)); }
  nav { position: fixed; z-index: 10; inset: auto 12px calc(12px + env(safe-area-inset-bottom)); max-width: 520px; margin: 0 auto; display: grid; grid-template-columns: repeat(5, 1fr);
    padding: 6px; border-radius: 24px; background: var(--raise); box-shadow: 0 4px 18px rgba(0, 0, 0, .25); }
  nav i { position: absolute; top: 6px; bottom: 6px; left: 6px; width: calc((100% - 12px) / 5); border-radius: 18px; background: var(--tint); will-change: transform; }
  nav button { position: relative; display: grid; justify-items: center; align-content: center; gap: 1px; min-height: 50px; padding: 0; background: none; color: var(--muted); font-size: 12px; font-weight: 500; transition: color .2s, scale .2s var(--spring); }
  nav button:active { scale: .92; }
  nav button[aria-current] { color: var(--accent); }
  .off { position: fixed; z-index: 30; inset: calc(8px + env(safe-area-inset-top)) 12px auto; max-width: 440px; margin: 0 auto; padding: 10px 16px; border-radius: 16px; background: var(--warn); color: var(--bg); font-weight: 500; text-align: center; }
  .note { position: fixed; z-index: 70; inset: auto 16px calc(96px + env(safe-area-inset-bottom)); width: fit-content; max-width: 480px; margin: 0 auto; padding: 12px 18px; border-radius: 18px; background: var(--btn); color: var(--on-btn); font-weight: 500; box-shadow: 0 6px 24px rgba(0, 0, 0, .3); }
  .note.bad { background: var(--fail); color: var(--bg) !important; }
</style>
