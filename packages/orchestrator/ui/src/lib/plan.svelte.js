// What can be changed about the plan and the people on it. Used by the Internet page and the page
// behind it. `panels` are the ones to read again afterwards.
import { act, say } from "./api.svelte.js";
import { open } from "./sheet.svelte.js";

export const save = (url, words, ...panels) => async (form) => {
  const ok = await act(url, form);
  if (ok) say(words);
  await Promise.all(panels.map((p) => p.load()));
  return ok;
};

const size = (r, label, units) => ({ type: "size", name: "limit", label, value: r.limit, unit: r.unit, units });

export function limits(setup, ...panels) {
  const limit = (r) => size(r, "Limit for each plan period", setup.data.units);
  const name = (value) => ({ name: "name", label: "Name", value, required: true, maxlength: 60 });
  const path = (r) => `/people/${encodeURIComponent(r.key)}`;
  return {
    who: (r) => open("form", {
      title: r.name, yes: "Save", text: r.too_close ? "This limit is close to the whole plan, so the plan could run out before it warns." : "",
      fields: [name(r.name), limit(r)], send: save(`${path(r)}/edit`, "Saved", setup, ...panels),
      remove: { label: "Remove person", title: `Remove ${r.name}?`, text: "Their devices become Not assigned.", yes: "Remove", danger: true, run: () => save(`${path(r)}/delete`, "Removed", setup, ...panels)() },
    }),
    pot: (r) => open("form", {
      title: `${r.name}, shared`, yes: "Save", text: r.default ? "Everyone without a limit of their own counts here." : "",
      fields: [limit(r)], send: save(`/quota/${encodeURIComponent(r.key)}/limit`, "Saved", setup, ...panels),
    }),
    add: () => open("form", {
      title: "Add a person", yes: "Add person", fields: [name(), limit({ limit: "", unit: setup.data.unit })], send: save("/people/add", "Added", setup, ...panels),
    }),
  };
}

export function renewals(plan, ...panels) {
  const note = (value = "") => ({ name: "note", label: "Note", value, placeholder: "Optional" });
  const all = (r) => size(r, "Plan size", plan.data.units);
  const start = (date, time) => [{ name: "start_date", label: "Date", type: "date", value: date, max: plan.data.today, required: true, half: true }, { name: "start_time", label: "Time", type: "time", value: time, required: true, half: true }];
  const zoned = (url, words) => (f) => save(url, words, plan, ...panels)({ ...f, tz: plan.data.tz });
  return {
    now: () => open("form", {
      title: "Renewed just now", yes: "Start a new period now", fields: [all(plan.data), note()], send: save("/quota/renew", "A new period has started", plan, ...panels),
    }),
    earlier: () => open("form", {
      title: "Renewed earlier", yes: "Save renewal", fields: [...start("", "00:00"), all(plan.data), note()],
      hint: `Times are in ${plan.data.tz}. The router's days change at ${plan.data.day_change} here. A renewal between two changes is counted from the next one.`,
      send: zoned("/quota-periods/add", "Renewal saved"),
    }),
    change: (p) => open("form", {
      title: p.label, yes: "Save", fields: [...start(p.date, p.time), all(p), note(p.note)], hint: `Times are in ${plan.data.tz}.`,
      send: zoned(`/quota-periods/${p.id}/edit`, "Saved"),
      remove: { label: "Delete period", title: "Delete this period?", text: p.label, yes: "Delete", danger: true, run: () => save(`/quota-periods/${p.id}/delete`, "Deleted", plan, ...panels)() },
    }),
  };
}
