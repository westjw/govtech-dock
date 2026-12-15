/* EVERY GROUP A COMPANY IS FILED UNDER, read by the page's own functions.
 *
 * A company sits on its main group and up to two more (four more for the
 * named suites, owner 2026-12-15). The readers that knew the main group alone
 * were the story ("filed under Finance & ERP." and nothing else), the card,
 * the search text, the group dropdowns and Market intel. This loads
 * index.html's inline script into a node vm, as jobcard_harness does, and
 * runs companyStory, coCard and coFilings on fixtures. selftest.py does the
 * asserting; this prints one JSON object.
 *
 * The stub DOM is a Proxy that answers every property and every call with
 * itself, except document.createElement, which hands back a plain object so
 * the card's innerHTML can be read. */
import { readFileSync } from "node:fs";
import vm from "node:vm";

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
    set() { return true; },
    apply() { return p; },
    construct() { return p; },
    has() { return true; },
  });
  return p;
}
const S = stub();
const element = () => ({ className: "", href: "", innerHTML: "", attrs: {},
  setAttribute(k, v) { this.attrs[k] = String(v); }, addEventListener() {},
  appendChild() {}, classList: { add() {}, remove() {}, toggle() {} }, style: {}, dataset: {},
  querySelector: () => S, querySelectorAll: () => [] });
const doc = new Proxy(S, { get(_t, k) {
  if (k === "createElement") return () => element();
  if (k === "addEventListener") return () => {};
  return S[k];
} });
const storage = { getItem: () => null, setItem() {}, removeItem() {}, clear() {}, key: () => null, length: 0 };
const ctx = {
  console: { log() {}, warn() {}, error() {}, info() {} },
  document: doc, window: undefined, navigator: S,
  location: { search: "", pathname: "/", hash: "", href: "http://x/", origin: "http://x", hostname: "x" },
  history: S, localStorage: storage, sessionStorage: storage,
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
const errors = [];
scripts.forEach((src, i) => {
  try { vm.runInContext(src, ctx, { filename: `index.html#script${i}` }); }
  catch (e) { errors.push(`script ${i}: ${e && e.message}`); }
});

const org = (over) => Object.assign({
  id: "acme-civic", name: "Acme Civic", sector: "General Gov", category: "Finance & ERP",
  open_roles: 0, enumerable: true, description: "", location: "", year_founded: null,
}, over);
const fixtures = {
  single: org({}),
  multi: org({ also: [{ sector: "General Gov", category: "Permitting & Licensing" },
                      { sector: "Courts & Justice", category: "Courts & Case Management" }] }),
  one_more: org({ also: [{ sector: "K-12 Schools", category: "Operations & SIS" }] }),
  schools: org({ schools_label: { quote: "Trusted by 400 school districts", url: "https://acme.example/k12" } }),
};
let out = {};
try {
  vm.runInContext(`D = {generated: "2026-12-15", logos: {}, postings: [], organizations: []};`, ctx);
  ctx.__fx = fixtures;
  out = vm.runInContext(`(() => { const r = {}; for (const [k, o] of Object.entries(__fx)) {
      const e = {};
      try { e.story = companyStory(o, [])[0]; } catch (x) { e.story = "THREW: " + x.message; }
      try { e.card = coCard(o, "", "", false).innerHTML; } catch (x) { e.card = "THREW: " + x.message; }
      try { e.filings = coFilings(o).map(f => f.sector + " / " + f.category); } catch (x) { e.filings = "THREW: " + x.message; }
      r[k] = e; }
    return r; })()`, ctx);
} catch (e) {
  errors.push(`calling the page's functions: ${e && e.message}`);
}
console.log(JSON.stringify({ errors, out }));
