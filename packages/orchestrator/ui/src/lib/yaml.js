// Colours for the settings file. Everything is escaped first: the result is put in the page as HTML.
const safe = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const mark = (kind, s) => `<span class="${kind}">${s}</span>`;
const value = (s) => {
  const t = s.trim();
  if (!t) return s;
  if (t[0] === "#") return mark("c", s);
  return mark(/^(true|false|null|~|-?\d+(\.\d+)?)$/i.test(t) ? "n" : "s", s);
};
const pair = (s) => s.replace(/([\w.-]+)(\s*:)(\s*)([^,}]*)/g, (_, k, colon, gap, v) => mark("k", k) + colon + gap + value(v));

const line = (raw) => {
  const s = safe(raw);
  if (/^\s*#/.test(s)) return mark("c", s);
  const key = s.match(/^(\s*(?:- )?)([\w.-]+)(:)(\s.*|)$/);
  if (key) return key[1] + mark("k", key[2]) + ":" + value(key[4]);
  const flow = s.match(/^(\s*(?:- )?\{)(.*)(\}\s*)$/);
  return flow ? flow[1] + pair(flow[2]) + flow[3] : s;
};
export const yaml = (text) => text.split("\n").map(line).join("\n");
