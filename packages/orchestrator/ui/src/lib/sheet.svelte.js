// What lies on top of the tabs: a page that slid in from the side, and the sheet that comes up
// from the bottom. Each is a step in the browser's history, so the phone's back button undoes it.
export const PAGES = { library: "/library", settings: "/config", downloads: "/downloads", plan: "/plan" };

const asked = Object.keys(PAGES).find((id) => PAGES[id] === location.pathname);
// a reload with the sheet open starts without it
if (history.state?.sheet) history.replaceState({ ...history.state, sheet: false }, "");
// left by an older version of the app, in which another page could lie here
if (history.state?.page && !PAGES[history.state.page]) history.replaceState(null, "");
// opened by its address: a tab lies under it, so there is somewhere to go back to
if (asked && !history.state?.page) {
  const tab = { downloads: "/internet", plan: "/internet", library: "/jobs" }[asked] ?? "/";
  history.replaceState(null, "", tab);
  history.pushState({ page: asked, depth: 1, tab }, "", PAGES[asked]);
}
const fromHistory = () => (history.state?.page ? { id: history.state.page, depth: history.state.depth } : null);

let sheet = $state.raw(null);
let page = $state.raw(fromHistory());
let onward = true;

/** The address of a page with its search filled in. Pages get it as `aim`. */
export const finding = (path, q) => `${path}#find=${encodeURIComponent(q)}`;
export const found = (aim) => (aim?.at.startsWith("find=") ? decodeURIComponent(aim.at.slice(5)) : null);

export const shown = () => sheet;
export const visited = () => page;
/** Whether the last step went deeper (true) or back. */
export const wentOn = () => onward;

/** `from` is the picture that was pressed: it travels into the sheet and back. */
export function open(kind, props, from = null) {
  if (!sheet) history.pushState({ ...history.state, sheet: true }, "");
  sheet = { kind, props, from };
}

export function close() {
  if (sheet && history.state?.sheet) history.back(); // ends in popstate below
  else sheet = null;
}

/** Slide to one of PAGES. */
export function visit(id) {
  if (id === page?.id) return close();
  const depth = (page?.depth ?? 0) + 1;
  // from the sheet: the page takes its place in the history
  history[sheet ? "replaceState" : "pushState"]({ page: id, depth, tab: history.state?.page ? history.state.tab : location.pathname }, "", PAGES[id]);
  onward = true;
  sheet = null;
  page = { id, depth };
}

/** Back to the tabs, however deep. */
export const surface = () => history.go(-page.depth - (sheet ? 1 : 0));

addEventListener("popstate", () => {
  sheet = null;
  const to = fromHistory();
  if (to?.id === page?.id) return;
  onward = (to?.depth ?? 0) > (page?.depth ?? 0);
  page = to;
});
