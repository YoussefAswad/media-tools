// The sheet that comes up from the bottom. One at a time; the phone's back button closes it.
let current = $state.raw(null);

export const shown = () => current;

/** `from` is the picture that was pressed: it travels into the sheet and back. */
export function open(kind, props, from = null) {
  if (!current) history.pushState({ sheet: true }, "");
  current = { kind, props, from };
}

export function close() {
  if (current && history.state?.sheet) history.back(); // ends in popstate below
  else current = null;
}

addEventListener("popstate", () => (current = null));
// a reload with the sheet open starts without it
if (history.state?.sheet) history.replaceState(null, "");
