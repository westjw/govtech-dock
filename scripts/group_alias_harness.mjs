/* OLD GROUP NAMES, READ BY THE REAL PAGE AND THE REAL FUNCTIONS.
 *
 * selftest (check_old_group_names_open_what_they_became) hands this a sample
 * `renamed` map on stdin and asserts on the one JSON object printed:
 *
 *   page  - index.html's own inline script in a node vm (as jobcard_harness
 *           runs it), with the few controls the URL handlers touch made real
 *           enough to refuse a value no option holds, as a <select> does:
 *           oldGroup, ?sec= through applyUrl, ?csec=/&ccat= through
 *           applyCoUrl (and its notice when nothing matches), saved rows;
 *   funcs - a copy of functions/ in a temp folder, with the map written
 *           between _renamed.js's markers as rename_group.py writes it:
 *           renamePair, renameSaved/cleanSaved, and an alert's settings
 *           (GET /api/alerts) for a subscription stored under an old name.
 *
 * Input: {"renamed": {...}, "orgs": [...], "sectors": {sector: [cats]},
 *         "page": [[label, query]], "co": [[label, query]],
 *         "pairs": [[sector, category]], "saved": [row], "alert_sector": str}
 */
import { readFileSync, cpSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";

const input = JSON.parse(readFileSync(0, "utf8"));
const out = { errors: [] };

/* ------------------------------------------------------------------ page */
const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const scripts = [...html.matchAll(/<script(\s[^>]*)?>([\s\S]*?)<\/script>/g)]
  .filter(m => !/\bsrc=/.test(m[1] || "") && !/type=["']?application\/(ld\+)?json/.test(m[1] || ""))
  .map(m => m[2]);

function stub() {
  const fn = function () { return p; };
  const p = new Proxy(fn, {
    get(_t, k) {
      if (k === Symbol.toPrimitive) return () => "";
      if (k === Symbol.iterator) return function* () {};
      if (k === "then") return undefined;
      if (k === "length") return 0;
      return p;
    },
    set() { return true; }, apply() { return p; }, construct() { return p; }, has() { return true; },
  });
  return p;
}
const S = stub();
const unesc = (s) => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<")
  .replace(/&gt;/g, ">").replace(/&amp;/g, "&");
/* A <select>: setting a value no option holds leaves it "" (selectedIndex
   -1), which is the behaviour the URL handlers are written against. */
function select(values) {
  const el = { tagName: "SELECT", _v: "", options: values.map(v => ({ value: v, text: v })) };
  Object.defineProperty(el, "value", {
    get() { return el._v; },
    set(v) { el._v = el.options.some(o => o.value === String(v)) ? String(v) : ""; },
  });
  Object.defineProperty(el, "selectedIndex", {
    get() { return el.options.findIndex(o => o.value === el._v); },
    set(i) { el._v = el.options[i] ? el.options[i].value : ""; },
  });
  Object.defineProperty(el, "innerHTML", {
    set(h) { el.options = [...String(h).matchAll(/<option value="([^"]*)"/g)].map(m => ({ value: unesc(m[1]), text: unesc(m[1]) })); },
    get() { return ""; },
  });
  return el;
}
let ELS = {};
const notices = [];
const doc = new Proxy(S, { get(_t, k) {
  if (k === "querySelector") return (sel) => ELS[sel] || S;
  if (k === "getElementById") return (id) => ELS["#" + id] || S;
  return S[k];
} });
const storage = { getItem: () => null, setItem() {}, removeItem() {}, clear() {}, key: () => null, length: 0 };
const ctx = {
  console: { log() {}, warn() {}, error() {}, info() {} },
  document: doc, navigator: S, history: S, localStorage: storage, sessionStorage: storage,
  location: { search: "", pathname: "/", hash: "", href: "http://x/", origin: "http://x", hostname: "x" },
  fetch: () => new Promise(() => {}), setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
  clearInterval() {}, requestAnimationFrame: () => 0, queueMicrotask() {},
  matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }),
  addEventListener() {}, removeEventListener() {}, getComputedStyle: () => S,
  IntersectionObserver: function () { return S; }, ResizeObserver: function () { return S; },
  MutationObserver: function () { return S; }, CustomEvent: function () { return S; },
  TextEncoder, TextDecoder, btoa, atob,
  URL, URLSearchParams, Intl, Date, Math, JSON, Promise, Map, Set, WeakMap, Symbol, Array, Object,
  String, Number, RegExp, Error, encodeURIComponent, decodeURIComponent, parseInt, parseFloat, isNaN,
};
ctx.window = ctx; ctx.self = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
scripts.forEach((src, i) => {
  try { vm.runInContext(src, ctx, { filename: `index.html#script${i}` }); }
  catch (e) { out.errors.push(`script ${i}: ${e && e.message}`); }
});
const run = (code) => vm.runInContext(code, ctx);
const fresh = () => {
  ELS = {
    "#j-sec": select(["", ...Object.keys(input.sectors)]),
    "#c-sec": select(["", ...Object.keys(input.sectors)]),
    "#c-cat": select([""]),
    "#c-secpage": { insertAdjacentHTML: (_w, h) => notices.push(h) },
  };
};
function page(renamed) {
  run(`D = ${JSON.stringify({ organizations: input.orgs, postings: [],
                              ...(renamed ? { renamed } : {}) })};`);
  const res = { oldGroup: {}, sec: {}, co: {}, saved: [] };
  for (const [s, c] of input.pairs) res.oldGroup[`${s}|${c || ""}`] = run(`oldGroup(${JSON.stringify(s)},${JSON.stringify(c || "")})`);
  for (const [label, q] of input.page) {
    fresh();
    ctx.__u = new URLSearchParams(q);
    run("applyUrl(__u)");
    res.sec[label] = { value: ELS["#j-sec"].value, dropped: run("DROPPED_FILTERS.map(d=>d.want)") };
  }
  for (const [label, q] of input.co) {
    fresh();
    run("syncCoCats()");            // as companies() draws it: every sub-sector
    notices.length = 0;
    ctx.__u = new URLSearchParams(q);
    run("applyCoUrl(__u)");
    res.co[label] = { sec: ELS["#c-sec"].value, cat: ELS["#c-cat"].value, notice: notices.join(" ") };
  }
  for (const row of input.saved) res.saved.push(unesc(run(`savedGroup(${JSON.stringify(row)})`)));
  return res;
}
try {
  out.page = page(input.renamed);
  out.today = page(null);
} catch (e) { out.errors.push(`page: ${e && e.stack}`); }

/* ------------------------------------------------------------- functions */
const tmp = mkdtempSync(join(tmpdir(), "gtd-alias-"));
try {
  cpSync(new URL("../functions", import.meta.url), join(tmp, "functions"), { recursive: true });
  const rp = join(tmp, "functions", "_renamed.js");
  const src = readFileSync(rp, "utf8");
  const MARKS = /(\/\* RENAMED \*\/)[\s\S]*?(\/\* \/RENAMED \*\/)/;
  if (!MARKS.test(src)) out.errors.push("functions/_renamed.js has no RENAMED markers to write between");
  const filled = src.replace(MARKS, (_m, a, b) => a + JSON.stringify(input.renamed, null, 1) + b);
  writeFileSync(rp, filled);
  const base = "file://" + tmp + "/functions/";
  const R = await import(base + "_renamed.js");
  const live = await import(new URL("../functions/_renamed.js", import.meta.url).href);
  out.funcs = { pairs: {}, today: {} };
  for (const [s, c] of input.pairs) {
    out.funcs.pairs[`${s}|${c || ""}`] = R.renamePair(s, c || null);
    out.funcs.today[`${s}|${c || ""}`] = live.renamePair(s, c || null);
  }
  out.funcs.shipped = live.RENAMED;
  const SV = await import(base + "_saved.js");
  out.funcs.renameSaved = input.saved.map(r => SV.renameSaved(r));
  out.funcs.cleanSaved = SV.cleanSaved(input.saved.map((r, i) => ({ id: `role-${i}`, title: "AE",
    company: "Acme", saved_at: "2026-12-01T00:00:00Z", ...r })), Date.parse("2026-12-14T00:00:00Z"));
  // an alert stored under an old sector, read back by its settings page
  const KV = new Map();
  const token = "t".repeat(48);
  KV.set("sub:" + token, JSON.stringify({ email: "pat@example.org", confirmed: true,
    prefs: { sector: input.alert_sector, family: null, states: [], companies: [] },
    saved: input.saved.map((r, i) => ({ id: `role-${i}`, ...r })) }));
  const env = { ALERTS: { get: async (k) => KV.get(k) ?? null, put: async (k, v) => KV.set(k, v),
                          delete: async (k) => KV.delete(k) } };
  const A = await import(base + "api/alerts.js");
  const res = await A.onRequestGet({ env, request: { url: `https://example.org/api/alerts?t=${token}`,
                                                     headers: new Map() } });
  const body = await res.json();
  out.funcs.alert = { status: res.status, sector: body.prefs && body.prefs.sector,
                      saved: (body.saved || []).map(r => [r.sector, r.category ?? null]),
                      stored: JSON.parse(KV.get("sub:" + token)).prefs.sector };
} catch (e) {
  out.errors.push(`functions: ${e && e.stack}`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
process.stdout.write(JSON.stringify(out));
