/* RUN THE DESK'S HELD-AT-MEDIUM VIEWS, not a copy of them (the owner, 2026-12-22).
 *
 * Floor names both readers agreed on below high confidence, and conference dates
 * one reader rated medium, are held by the Sunday scrub and shown on the desk:
 * "show me them now and put something on admin board that flags it" and "admin
 * page, differentiating them from high confidence and saying the problem". This
 * loads admin.html's script into a node vm with the small DOM the other desk
 * harnesses use (copied from placement_desk_harness.mjs, so neither reaches into
 * the other), draws RENDER.floornames, RENDER.calendar for a medium-held row, a
 * row on file at high, one on file at medium and a past edition held at medium,
 * and Waiting on you's two flag lines, presses their buttons, and prints one JSON
 * object of scenario -> what the page showed and sent. selftest.py asserts
 * (check_the_held_desk_draws_medium_apart_from_high). Fixtures only. */
import { readFileSync } from "node:fs";
import vm from "node:vm";

const PAGE = new URL("../admin.html", import.meta.url);

// --- a DOM just big enough ---------------------------------------------------
function makeDom() {
  const observers = [];
  const doc = {};
  class Node_ {
    constructor() { this.childNodes = []; this.parentNode = null; }
    get firstChild() { return this.childNodes[0] || null; }
    get children() { return this.childNodes.filter(n => n instanceof El); }
    _changed() {
      for (const o of observers) if (o.target === this && o.active && !o.pending) {
        o.pending = true;
        queueMicrotask(() => { o.pending = false; if (o.active) o.cb([], o); });
      }
    }
    appendChild(n) {
      if (typeof n === "string") n = new Text_(n);
      if (n.parentNode) n.parentNode.removeChild(n);
      this.childNodes.push(n); n.parentNode = this; this._changed(); return n;
    }
    append(...ns) { ns.forEach(n => this.appendChild(n)); }
    prepend(n) { this.insertBefore(n, this.firstChild); }
    removeChild(n) {
      const i = this.childNodes.indexOf(n);
      if (i >= 0) { this.childNodes.splice(i, 1); n.parentNode = null; this._changed(); }
      return n;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (typeof n === "string") n = new Text_(n);
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      this.childNodes.splice(i < 0 ? this.childNodes.length : i, 0, n);
      n.parentNode = this; this._changed(); return n;
    }
    replaceChild(n, old) { this.insertBefore(n, old); this.removeChild(old); return old; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    replaceWith(n) { if (this.parentNode) this.parentNode.replaceChild(n, this); }
    before(n) { if (this.parentNode) this.parentNode.insertBefore(n, this); }
    after(n) {
      if (!this.parentNode) return;
      const sib = this.parentNode.childNodes[this.parentNode.childNodes.indexOf(this) + 1];
      this.parentNode.insertBefore(n, sib || null);
    }
    get textContent() { return this.childNodes.map(c => c.textContent).join(""); }
    set textContent(v) {
      this.childNodes.forEach(c => { c.parentNode = null; });
      this.childNodes = [];
      if (v !== "" && v != null) this.appendChild(new Text_(String(v))); else this._changed();
    }
  }
  class Text_ extends Node_ {
    constructor(t) { super(); this.data = t; }
    get textContent() { return this.data; }
    set textContent(v) { this.data = String(v); }
  }
  class ClassList {
    constructor(e) { this.e = e; }
    _get() { return (this.e.className || "").split(/\s+/).filter(Boolean); }
    add(...c) { const s = new Set(this._get()); c.forEach(x => s.add(x)); this.e.className = [...s].join(" "); }
    remove(...c) { this.e.className = this._get().filter(x => !c.includes(x)).join(" "); }
    contains(c) { return this._get().includes(c); }
    toggle(c, f) { const on = f === undefined ? !this.contains(c) : f; if (on) this.add(c); else this.remove(c); return on; }
  }
  class El extends Node_ {
    constructor(tag) {
      super(); this.tagName = tag.toUpperCase(); this.className = ""; this.id = "";
      this.dataset = {}; this.attrs = {}; this.style = {}; this.classList = new ClassList(this);
      this.disabled = false; this.value = "";
    }
    set innerHTML(v) { this.textContent = v ? String(v) : ""; }
    get innerHTML() { return this.textContent; }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
    getAttribute(k) {
      if (k === "id") return this.id || null;
      if (k === "class") return this.className;
      if (k.startsWith("data-")) { const d = this.dataset[k.slice(5)]; return d === undefined ? null : d; }
      return k in this.attrs ? this.attrs[k] : null;
    }
    removeAttribute(k) { delete this.attrs[k]; }
    focus() { doc.activeElement = this; }
    scrollIntoView() {}
    blur() { if (doc.activeElement === this) doc.activeElement = doc.body; }
    click() { if (!this.disabled && this.onclick) this.onclick({ preventDefault() {}, target: this }); }
    addEventListener() {}
    querySelectorAll(sel) { return qsa(this, sel); }
    querySelector(sel) { return qsa(this, sel)[0] || null; }
    closest(sel) {
      const parts = parse(sel);
      for (let n = this; n instanceof El; n = n.parentNode)
        if (parts.some(p => matchComplex(n, p))) return n;
      return null;
    }
    get previousElementSibling() {
      if (!this.parentNode) return null;
      const s = this.parentNode.children; return s[s.indexOf(this) - 1] || null;
    }
  }
  // selectors: tag#id.cls[attr=v] joined by ' ', '>' or '+', comma lists
  function parse(sel) {
    return sel.split(",").map(s => s.trim()).filter(Boolean).map(s => {
      const out = []; let comb = " ";
      for (const t of s.replace(/\s*([>+])\s*/g, " $1 ").split(/\s+/)) {
        if (t === ">" || t === "+") { comb = t; continue; }
        out.push({ comb, c: compound(t) }); comb = " ";
      }
      return out;
    });
  }
  function compound(t) {
    const c = { tag: null, id: null, cls: [], attrs: [] };
    const re = /([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]/g;
    let m;
    while ((m = re.exec(t))) {
      if (m[1] && m.index === 0) c.tag = m[1].toUpperCase();
      else if (m[2]) c.id = m[2];
      else if (m[3]) c.cls.push(m[3]);
      else if (m[4]) c.attrs.push([m[4], m[5]]);
    }
    return c;
  }
  function matchCompound(e, c) {
    if (!(e instanceof El)) return false;
    if (c.tag && e.tagName !== c.tag) return false;
    if (c.id && e.id !== c.id) return false;
    for (const k of c.cls) if (!e.classList.contains(k)) return false;
    for (const [k, v] of c.attrs) {
      const a = e.getAttribute(k);
      if (a === null || a === undefined) return false;
      if (v !== undefined && String(a) !== v) return false;
    }
    return true;
  }
  function matchComplex(e, parts, i = parts.length - 1) {
    if (!matchCompound(e, parts[i].c)) return false;
    if (i === 0) return true;
    const comb = parts[i].comb;
    if (comb === ">") return e.parentNode instanceof El && matchComplex(e.parentNode, parts, i - 1);
    if (comb === "+") { const p = e.previousElementSibling; return !!p && matchComplex(p, parts, i - 1); }
    for (let a = e.parentNode; a instanceof El; a = a.parentNode)
      if (matchComplex(a, parts, i - 1)) return true;
    return false;
  }
  function walk(root, f) { for (const c of root.childNodes) if (c instanceof El) { f(c); walk(c, f); } }
  function qsa(root, sel) {
    const parts = parse(sel); const out = [];
    walk(root, e => { if (parts.some(p => matchComplex(e, p))) out.push(e); });
    return out;
  }
  const docEl = new El("html"), body = new El("body");
  docEl.appendChild(body);
  const listeners = {};
  Object.assign(doc, {
    documentElement: docEl, body, activeElement: body,
    createElement: t => new El(t), createTextNode: t => new Text_(String(t)),
    querySelector: s => docEl.querySelector(s), querySelectorAll: s => docEl.querySelectorAll(s),
    getElementById: id => docEl.querySelector("#" + id),
    addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); },
    _listeners: listeners,
  });
  class MO {
    constructor(cb) { this.cb = cb; this.active = false; }
    observe(target) { this.target = target; this.active = true; observers.push(this); }
    disconnect() { this.active = false; }
  }
  return { doc, MO };
}

// --- the page, against a server that answers in order --------------------
function load(handlers) {
  const page = readFileSync(PAGE, "utf8");
  let script = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1])
    .reduce((a, b) => (b.length > a.length ? b : a));
  script = script.replace(/\nboot\(\);\n/, "\n");
  script += "\n;globalThis.__get = () => ({RENDER});"
          + " globalThis.__set = (m, s) => { META = m; SCHEMA = s; TAB = 'calendar'; };\n";
  const { doc, MO } = makeDom();
  const view = doc.createElement("div"); view.id = "view";
  doc.body.append(view);
  const pending = [], log = [];
  const ctx = {
    console, document: doc, MutationObserver: MO, setTimeout: () => 0, clearTimeout() {},
    setInterval: () => 1, clearInterval: () => {}, queueMicrotask, Promise, URL, URLSearchParams,
    location: { href: "http://127.0.0.1:8795/", search: "", hash: "", pathname: "/" },
    history: { replaceState() {} }, confirm: () => true,
    fetch: (path, init) => new Promise(resolve => {
      pending.push({ path, body: init && init.body ? JSON.parse(init.body) : null, resolve });
    }),
  };
  ctx.window = ctx; ctx.globalThis = ctx;
  ctx.addEventListener = () => {};
  ctx.Option = function (t, v) { const o = doc.createElement("option"); o.textContent = t; o.value = v; return o; };
  ctx.gtdCode = { get: () => "ABC123", set() {} };
  vm.createContext(ctx);
  vm.runInContext(script, ctx, { filename: "admin.html" });
  ctx.__set({ counts: {}, labels: {}, filterable: [], generated: "2026-12-15" }, SCHEMA);
  const flush = () => new Promise(r => setImmediate(r));
  async function drain() {
    for (;;) {
      await flush();
      const q = pending.shift();
      if (!q) return;
      const u = new URL(q.path, "http://x");
      const h = handlers[u.pathname];
      const [status, ans] = h ? h(u, q.body) : [200, { counts: {}, labels: {} }];
      log.push([u.pathname, q.body]);
      q.resolve({ status, json: async () => JSON.parse(JSON.stringify(ans)) });
      for (let i = 0; i < 5; i++) await flush();
    }
  }
  return { ctx, doc, drain, log, flush };
}

const SCHEMA = { sectors: [] };
const handlers = {
  "/api/dismiss": () => [200, { ok: true, message: "dismissed" }],
  "/api/queues": () => [200, { counts: {}, labels: {}, filterable: [] }],
};
const chips = (n, cls) => n.querySelectorAll("span.chip").filter(c => !cls || c.classList.contains(cls))
  .map(c => c.textContent);
const buttonsOf = n => n.querySelectorAll("button").map(b => b.textContent);
const sent = (log, path) => log.filter(([p]) => p === path).map(([, b]) => b);

const HELD_WHY = "Both readers agreed, but at least one was not highly confident. Only high "
  + "lands by your rule, so it is held for you: not on the board.";
const name = (over) => Object.assign({
  id: "exhibitors_Fix_Expo_2099.json|alder permit cloud", name: "Alder Permit Cloud",
  conference: "Fix Expo", event: "Fix Expo 2099", file: "exhibitors_Fix_Expo_2099.json",
  floor_url: "https://fix-expo.test/exhibitors", agreed: "vendor", readers: "vendor|vendor",
  confidence: "medium", says: HELD_WHY, by: "agent:scrub-floors", on: "2099-01-04" }, over || {});
const MEDIUM_WHY = "a reader rated it medium: held until you rule on medium dates (DATES_MEDIUM)";
const date = (over) => Object.assign({
  kind: "passed", rank: 0, says: "ran 90 days ago and no next edition is on file",
  id: "Alpha Summit 2098", conference: "Alpha Summit", dates: "October 3-6, 2098",
  url: "https://alpha-assoc.test/summit", city: "Old Town, ST", department: null, flagship: null,
  confidence: "high", source: "https://alpha-assoc.test/summit", confirmed_state: null }, over || {});

async function floorRow(row) {
  const S = load(handlers);
  const n = S.ctx.__get().RENDER.floornames(row);
  const list = S.doc.createElement("div");
  S.doc.getElementById("view").appendChild(list);
  list.appendChild(n);
  const out = { text: n.textContent, warn: chips(n, "warn"), buttons: buttonsOf(n) };
  n.querySelectorAll("button")[0].click(); await S.drain();
  out.sent = sent(S.log, "/api/dismiss");
  out.removed = !n.parentNode;
  out.other_calls = S.log.map(([p]) => p).filter(p => p !== "/api/dismiss" && !p.startsWith("/api/queues"));
  return out;
}

function dateRow(row) {
  const S = load(handlers);
  const n = S.ctx.__get().RENDER.calendar(row);
  S.doc.getElementById("view").appendChild(n);
  return { text: n.textContent, warn: chips(n, "warn"), chips: chips(n) };
}

async function siteRow() {
  const S = load(handlers);
  const n = S.ctx.__get().RENDER.sitemedium({ id: "Gamma Assembly 2099", conference: "Gamma Assembly",
    event: "Gamma Assembly 2099", dates: "May 2-5, 2099", city: "Reno, NV", source: "https://gamma.test/assembly",
    checked: "2098-10-20", says: "On the public site at medium confidence: a reader rated this date medium." });
  const list = S.doc.createElement("div");
  S.doc.getElementById("view").appendChild(list);
  list.appendChild(n);
  const out = { text: n.textContent, warn: chips(n, "warn"), chips: chips(n), buttons: buttonsOf(n) };
  n.querySelectorAll("button")[0].click(); await S.drain();
  out.sent = sent(S.log, "/api/dismiss");
  out.removed = !n.parentNode;
  out.other_calls = S.log.map(([p]) => p).filter(p => p !== "/api/dismiss" && !p.startsWith("/api/queues"));
  return out;
}

async function watch() {
  const S = load(handlers);
  const opened = [];
  S.ctx.goQueue = q => { opened.push(q); };
  const host = S.doc.createElement("div");
  S.doc.getElementById("view").appendChild(host);
  S.ctx.dkQuestions(host, { questions: [], watch: [
    { queue: "floornames", n: 3, text: "3 floor name(s) on 1 floor(s) held: both readers agreed, not at high confidence." },
    { queue: "calendar", n: 1, text: "1 conference date(s) found at medium confidence, held for you (not on the site)." },
    { queue: "sitemedium", n: 14, text: "14 conference date(s) on the public site at medium confidence: you said leave them up, flagged for a look." }] });
  host.querySelectorAll("button").filter(b => b.textContent === "Open it").forEach(b => b.click());
  await S.drain();
  return { lines: host.querySelectorAll("p").map(p => p.textContent), opened };
}

const out = {};
const run = async (k, f) => { try { out[k] = await f(); } catch (e) { out[k] = { threw: String(e && e.stack) }; } };
await run("floornames", () => floorRow(name()));
await run("not_a_company", () => floorRow(name({ name: "Member Login", agreed: "not_a_company",
  readers: "not_a_company|not_a_company", id: "exhibitors_Fix_Expo_2099.json|member login" })));
await run("medium", () => dateRow(date({ medium: { side: "next", dates: "October 9-12, 2099", city: "Phoenix, AZ",
  source: "https://alpha-assoc.test/summit-2099", ratings: ["high", "medium"], code: "medium", why: MEDIUM_WHY,
  on: "2099-01-04" } })));
await run("same_city", () => dateRow(date({ city: "Phoenix, AZ", medium: { side: "next", dates: "October 9-12, 2099",
  city: "Phoenix, AZ", source: "https://alpha-assoc.test/summit-2099", ratings: ["high", "medium"], code: "medium",
  why: MEDIUM_WHY, on: "2099-01-04" } })));
await run("high", () => dateRow(date()));
await run("landed_medium", () => dateRow(date({ confidence: "medium" })));
await run("past", () => dateRow(date({ kind: "undated", dates: null, city: null, confidence: "unannounced",
  medium: { side: "past", dates: "March 3-5, 2099", source: "https://delta.test/", ratings: ["medium", "medium"],
            code: "medium", why: MEDIUM_WHY, on: "2099-01-04" } })));
await run("sitemedium", siteRow);
await run("watch", watch);
console.log(JSON.stringify(out));
