<script>
  // A title on other sites, as their logos. In pairs: yours, the databases, the ratings.
  // Logos: dashboard-icons (Apache 2.0), and simple-icons (CC0) for IMDb and Rotten Tomatoes.
  import imdb from "../sites/imdb.svg";
  import radarr from "../sites/radarr.svg";
  import rotten from "../sites/rottentomatoes.svg";
  import sonarr from "../sites/sonarr.svg";
  import tmdb from "../sites/tmdb.svg";
  import trakt from "../sites/trakt.svg";
  import tvdb from "../sites/tvdb.svg";

  let { links } = $props();
  const GROUPS = [
    ["Yours", { Sonarr: sonarr, Radarr: radarr, Trakt: trakt }],
    ["Databases", { TMDb: tmdb, TVDB: tvdb }],
    ["Ratings", { IMDb: imdb, "Rotten Tomatoes": rotten }],
  ];
  const groups = $derived(GROUPS.map(([name, icons]) => [name, links.filter(([site]) => icons[site]).map(([site, url]) => [site, url, icons[site]])]).filter(([, found]) => found.length));
</script>

<nav aria-label="Open it on">
  {#each groups as [name, found] (name)}
    <div role="group" aria-label={name}>
      {#each found as [site, url, icon] (site)}<a href={url} target="_blank" rel="noopener noreferrer" aria-label={site} title={site}><img src={icon} alt="" draggable="false" /></a>{/each}
    </div>
  {/each}
</nav>

<style>
  nav { display: flex; gap: 10px; }
  div { flex: 1; display: flex; border-radius: 99px; background: var(--raise); }
  a { flex: 1; display: grid; place-items: center; height: 52px; border-radius: 99px; transition: transform .2s var(--spring); }
  a:active { transform: scale(.88); }
  img { display: block; width: 30px; height: 30px; object-fit: contain; }
</style>
