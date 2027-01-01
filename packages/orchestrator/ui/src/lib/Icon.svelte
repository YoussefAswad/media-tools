<script>
  let { name } = $props();
  const PATHS = {
    overview: "M4 11l8-7 8 7v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z",
    activity: "M3 12h4l3-8 4 16 3-8h4",
    upcoming: "M4 6h16v14H4zM4 10.5h16M8 3v4M16 3v4",
    more: "M5 12h.01M12 12h.01M19 12h.01",
    left: "M14.5 5.5L8 12l6.5 6.5",
    right: "M9.5 5.5L16 12l-6.5 6.5",
  };
</script>

<svg viewBox="0 0 24 24" aria-hidden="true" class:fat={name === "more"}><path d={PATHS[name]} /></svg>

<style>
  svg { width: 22px; height: 22px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.9; stroke-linecap: round; stroke-linejoin: round; }
  .fat { stroke-width: 3.4; }
</style>
