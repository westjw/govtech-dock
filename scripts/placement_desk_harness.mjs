/* RUN THE DESK'S EXTRA-GROUP ACTIONS, not a copy of them.
 *
 * A company sits on its main group and up to two more (owner, 2026-12-15).
 * The desk's Also button was an add/remove TOGGLE: pressed on a group the
 * company already held it took that group away, and a double-click added
 * then removed. Add, Remove and Make main are three actions now, and Add
 * needs their own words naming that buyer with the link. This loads
 * admin.html's script into a node vm with the small DOM admin_shift_harness
 * uses (copied, so neither harness reaches into the other), draws the two
 * placement queues' rows and the Sort board, presses their buttons against a
 * server that answers in order, and prints one JSON object of scenario ->
 * what was sent and what the page showed. selftest.py does the asserting.
 * It also draws a Duplicates row whose merge is refused until some roles are
 * ruled, and rules them from the rows it draws (refusedMerge), and a group of
 * three whose second drop is refused after the first merged (threeMerge). */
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
          + " globalThis.__set = (m, s) => { META = m; SCHEMA = s; TAB = 'placement'; };\n";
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

const SCHEMA = { sectors: [
  { name: "General Gov", categories: ["Finance & ERP", "Suppliers & Services"] },
  { name: "Public Safety", categories: ["Police", "Fire"] },
  { name: "K-12 Schools", categories: ["Transportation", "Operations & SIS"] } ] };
const ok = msg => () => [200, { ok: true, message: msg }];
const handlers = {
  "/api/also": ok("added"), "/api/also-remove": ok("removed"), "/api/also-promote": ok("promoted"),
  "/api/queues": () => [200, { counts: {}, labels: {}, filterable: [] }],
};
const buttons = (n, text) => n.querySelectorAll("button").filter(b => b.textContent === text);
const inputs = n => n.querySelectorAll("input");
const toasts = doc => doc.body.querySelectorAll(".toast").map(t => t.textContent);
const sent = (log, path) => log.filter(([p]) => p === path).map(([, b]) => b);

async function queueRow(kind) {
  const S = load(handlers);
  const R = S.ctx.__get().RENDER;
  const co = kind === "placement"
    ? { id: "acme", name: "Acme", description: "police and fire software",
        current: { sector: "Public Safety", category: "Police" },
        suggested: { sector: "K-12 Schools", category: "Transportation" }, why: ["school"],
        also: [{ sector: "Public Safety", category: "Fire", quote: "fire departments use it",
                 url: "https://acme.example/fire" }] }
    : { id: "acme", name: "Acme", sector: "Public Safety", category: "Police",
        proposed_sector: "K-12 Schools", proposed_category: "Transportation", confidence: "medium",
        description: "police and fire software",
        also: [{ sector: "Public Safety", category: "Fire", quote: "fire departments use it",
                 url: "https://acme.example/fire" }] };
  const n = R[kind](co);
  S.ctx.document.getElementById("view").appendChild(n);
  const out = { text: n.textContent };
  const add = buttons(n, kind === "placement" ? "Also file it there" : "Also file here")[0];
  out.has_add = !!add;
  out.toggle_words = /Remove that extra filing/.test(n.textContent);
  out.remove_buttons = buttons(n, "Remove").length;
  out.main_buttons = buttons(n, "Make main").length;
  // 1. an add with no words is not sent
  add.click(); await S.drain();
  out.bare_add_sent = sent(S.log, "/api/also").length;
  out.bare_add_toast = toasts(S.doc).pop() || "";
  // 2. a link that is not one is not sent
  const [q, u] = inputs(n).filter(i => /their words|https:/.test(i.placeholder || ""));
  q.value = "  trusted by 400 school districts  "; u.value = "acme.example/k12";
  add.click(); await S.drain();
  out.bad_url_sent = sent(S.log, "/api/also").length;
  // 3. with both, one press sends one add, a double press still one
  u.value = "https://acme.example/k12";
  add.click(); add.click(); await S.drain();
  out.adds = sent(S.log, "/api/also");
  // 4. Remove sends also-remove for that extra and takes its row away
  const S2 = load(handlers);
  const n2 = S2.ctx.__get().RENDER[kind](JSON.parse(JSON.stringify(co)));
  S2.ctx.document.getElementById("view").appendChild(n2);
  buttons(n2, "Remove")[0].click(); await S2.drain();
  out.removes = sent(S2.log, "/api/also-remove");
  out.after_remove_buttons = buttons(n2, "Remove").length;
  // 5. Make main sends also-promote and the row leaves the queue
  const S3 = load(handlers);
  const n3 = S3.ctx.__get().RENDER[kind](JSON.parse(JSON.stringify(co)));
  S3.ctx.document.getElementById("view").appendChild(n3);
  buttons(n3, "Make main")[0].click(); await S3.drain();
  out.promotes = sent(S3.log, "/api/also-promote");
  out.row_left = !n3.parentNode;
  // 6. a refused add says why
  const S4 = load({ ...handlers, "/api/also": () => [200, { error: "Acme already sits on A and B. A company may hold 3" }] });
  const n4 = S4.ctx.__get().RENDER[kind](JSON.parse(JSON.stringify(co)));
  S4.ctx.document.getElementById("view").appendChild(n4);
  const [q4, u4] = inputs(n4).filter(i => /their words|https:/.test(i.placeholder || ""));
  q4.value = "words"; u4.value = "https://acme.example/x";
  buttons(n4, kind === "placement" ? "Also file it there" : "Also file here")[0].click(); await S4.drain();
  out.refused_toast = toasts(S4.doc).pop() || "";
  out.row_kept_on_refusal = !!n4.parentNode;
  return out;
}

// THE PLACEMENT CARD'S EXTRA GROUPS WITH THEIR ROLES (blind review, 2026-12-15): an
// extra in another group lists the roles the rule files there and why, as the Sort
// board's card does; one that holds none says so; Remove takes its lines away too.
async function placementRoles() {
  const S = load(handlers);
  const co = { id: "acme", name: "Acme", description: "police and fire software",
    current: { sector: "Public Safety", category: "Police" },
    suggested: { sector: "K-12 Schools", category: "Transportation" }, why: ["school"],
    also: [{ sector: "Public Safety", category: "Fire", quote: "fire departments use it",
             url: "https://acme.example/fire" },
           { sector: "General Gov", category: "Finance & ERP", quote: "city finance offices",
             url: "https://acme.example/gov", roles: [
               { title: "Account Executive", opening_id: "acme::Account Executive", by: "read",
                 on: "2026-12-16", quote: "sold to <b>city</b> finance offices", title_names: false },
               { title: "Sales Engineer", opening_id: "acme::Sales Engineer", by: "matcher", on: null,
                 quote: null, title_names: false, why: "ad changed since its read" } ] },
           { sector: "K-12 Schools", category: "Operations & SIS", quote: "school offices",
             url: "https://acme.example/k12", roles: [] }] };
  const n = S.ctx.__get().RENDER.placement(co);
  S.ctx.document.getElementById("view").appendChild(n);
  const lines = () => n.querySelectorAll(".extras .roles .why").map(w => w.textContent);
  const out = { lines: lines(), markup: n.querySelectorAll(".extras .roles b").length };
  buttons(n, "Remove")[1].click(); await S.drain();
  out.removes = sent(S.log, "/api/also-remove");
  out.after_remove = lines();
  return out;
}

async function sortBoard(off = false) {
  const S = load({ ...handlers, "/api/sort/companies": () => [200, off ? {
    // the nightly read switched off and no read on file: the server sends no buyer_reads
    sector: "Public Safety", sectors: ["Public Safety", "General Gov"], categories: ["Police", "Fire"],
    companies: [{ id: "acme", name: "Acme", category: "Police", postings: 2, ats: "greenhouse" }] } : {
    sector: "Public Safety", sectors: ["Public Safety", "General Gov"], categories: ["Police", "Fire"],
    companies: [
      { id: "acme", name: "Acme", category: "Police", postings: 2, ats: "greenhouse" },
      { id: "acme", name: "Acme", category: "Fire", postings: 2, ats: "greenhouse",
        also: true, main: "Public Safety / Police" },
      { id: "tyler", name: "Tyler", category: "Fire", postings: 9, ats: "workday",
        also: true, main: "General Gov / Finance & ERP",
        // the roles the rule files on an extra in another group, and why (2026-12-15)
        roles: [
          { title: "Account Executive", opening_id: "tyler::Account Executive", by: "read", on: "2026-12-16",
            quote: "serving fire departments <b>across</b> Texas", title_names: false },
          { title: "Fire Records Specialist", opening_id: "tyler::Fire Records Specialist", by: "read",
            on: "2026-12-16", quote: null, title_names: true },
          { title: "Sales Engineer", opening_id: "tyler::Sales Engineer", by: "matcher", on: null,
            quote: null, title_names: false, why: "ad changed since its read" },
          { title: "Fire Analyst", opening_id: "tyler::Fire Analyst", by: "matcher", on: null,
            quote: null, title_names: false, why: "no read yet" } ] } ],
    buyer_reads: { read: 7, fallback: 3, why: { "ad changed since its read": 1, "no read yet": 2 }, disagree: [
      { company: "Tyler", title: "Account Executive", opening_id: "tyler::Account Executive", on: "2026-12-16",
        model: ["Public Safety"], matcher: [], quotes: { "Public Safety": "serving fire departments <b>across</b> Texas" },
        postings: 2 } ] } }] });
  const host = S.ctx.document.createElement("div"), bar = S.ctx.document.createElement("div");
  let threw = null;
  const p = S.ctx.drawCompanies(host, bar).catch(e => { threw = String(e && e.stack); });
  await S.drain(); await p;
  if (threw) return { threw };
  const cards = host.querySelectorAll(".cd");
  const reads = bar.querySelector(".buyerreads");
  return {
    count: (bar.querySelector(".count") || {}).textContent,
    cards: cards.map(c => ({ text: c.textContent, draggable: c.draggable,
                             why: c.querySelectorAll(".why").map(w => w.textContent),
                             markup: c.querySelectorAll("b").length })),
    reads: reads ? reads.textContent : null,
    reads_lines: reads ? reads.querySelectorAll(".dis").map(x => x.textContent) : [],
    reads_markup: reads ? reads.querySelectorAll("b").length : 0,
  };
}

// A MERGE REFUSED UNTIL SOME ROLES ARE RULED (review, 2026-12-15, round 4):
// the Duplicates row draws the refusal's rule_first rows under the pair, and
// In scope / Not this board posts /api/scope on each id a row names - two for
// rulings that disagree - before Keep this one merges.
async function refusedMerge() {
  const refusal = { error: "Keep Co has roles of its own titled 'Account Executive' (keepco::Account Executive)",
    rule_first: [
      { title: "Account Executive", ids: ["keepco::Account Executive"], says: "Keep Co's own roles titled so" },
      { title: "Sales Engineer", ids: ["dropco::Sales Engineer", "keepco::Sales Engineer"],
        says: "'Sales Engineer' is out of scope under dropco and in scope under keepco" } ] };
  let merges = 0;
  const S = load({ ...handlers,
    "/api/merge": () => [200, ++merges === 1 ? refusal : { ok: true, message: "merged Drop Co into Keep Co" }],
    "/api/scope": () => [200, { ok: true, message: "kept on the board; takes effect on the next build" }] });
  const g = { key: "keep co", members: [
    { id: "keepco", name: "Keep Co", sector: "Public Safety", category: "Police",
      website: "https://keep.example", ats: "greenhouse", postings: 3 },
    { id: "dropco", name: "Drop Co", sector: "Public Safety", category: "Police",
      website: null, ats: "unknown", postings: 0 } ] };
  const n = S.ctx.__get().RENDER.duplicates(g);
  S.ctx.document.getElementById("view").appendChild(n);
  const out = { before_rows: n.querySelectorAll(".rulefirst .row").length };
  buttons(n, "Keep this one")[0].click(); await S.drain();
  out.merges = sent(S.log, "/api/merge");
  out.refused_toast = toasts(S.doc).pop() || "";
  out.item_kept = !!n.parentNode;
  const rows = n.querySelectorAll(".rulefirst .row");
  out.rows = rows.map(r => r.textContent);
  out.row_buttons = rows.map(r => r.querySelectorAll("button").map(b => b.textContent));
  buttons(rows[0], "In scope")[0].click(); await S.drain();
  buttons(rows[1], "Not this board")[0].click(); await S.drain();
  out.scopes = sent(S.log, "/api/scope");
  out.rows_left = n.querySelectorAll(".rulefirst .row").length;
  out.after = (n.querySelector(".rulefirst") || { textContent: "" }).textContent;
  buttons(n, "Keep this one")[0].click(); await S.drain();
  out.merges_after = sent(S.log, "/api/merge").length;
  out.item_left = !n.parentNode;
  return out;
}

// A GROUP OF THREE, ONE MERGED AND ONE REFUSED (review, 2026-12-15, round 5):
// the next press posted the merged member again, act_merge answered "company
// not found" for an id no longer on file, and the refused one was never
// retried. The server here merges dropb, refuses dropc until its title is
// ruled, and answers as act_merge does for an id already merged.
async function threeMerge() {
  const merged = new Set(), ruled = new Set();
  const S = load({ ...handlers,
    "/api/merge": (u, b) => {
      if (merged.has(b.keep) || merged.has(b.drop)) return [200, { error: "company not found" }];
      if (b.drop === "dropc" && !ruled.has("keepco::Account Executive"))
        return [200, { error: "Keep Co has roles of its own titled 'Account Executive' (keepco::Account Executive)",
          rule_first: [{ title: "Account Executive", ids: ["keepco::Account Executive"],
                         says: "Keep Co's own roles titled so" }] }];
      merged.add(b.drop);
      return [200, { ok: true, message: `merged ${b.drop} into ${b.keep}` }];
    },
    "/api/scope": (u, b) => { ruled.add(b.id); return [200, { ok: true, message: "kept on the board" }]; } });
  const mem = (id, name, postings) => ({ id, name, sector: "General Gov", category: "Finance & ERP",
    website: `https://${id}.example`, ats: "workday", postings });
  const g = { key: "keep co", members: [mem("keepco", "Keep Co", 3), mem("dropb", "Drop B", 1),
                                        mem("dropc", "Drop C", 0)] };
  const n = S.ctx.__get().RENDER.duplicates(g);
  S.ctx.document.getElementById("view").appendChild(n);
  const out = { before_columns: n.querySelectorAll(".mem").length };
  buttons(n, "Keep this one")[0].click(); await S.drain();
  out.first = sent(S.log, "/api/merge");
  out.first_toast = toasts(S.doc).pop() || "";
  out.columns = n.querySelectorAll(".mem").map(c => c.firstChild.textContent);
  out.head = n.querySelector("h3").textContent;
  out.rows = n.querySelectorAll(".rulefirst .row").length;
  buttons(n.querySelectorAll(".rulefirst .row")[0], "In scope")[0].click(); await S.drain();
  out.after = (n.querySelector(".rulefirst") || { textContent: "" }).textContent;
  buttons(n, "Keep this one")[0].click(); await S.drain();
  out.second = sent(S.log, "/api/merge").slice(out.first.length);
  out.toasts = toasts(S.doc);
  out.merged = [...merged].sort();
  out.item_left = !n.parentNode;
  return out;
}

const out = {};
try { out.miscategorized = await queueRow("miscategorized"); } catch (e) { out.miscategorized = { threw: String(e && e.stack) }; }
try { out.placement = await queueRow("placement"); } catch (e) { out.placement = { threw: String(e && e.stack) }; }
try { out.placement_roles = await placementRoles(); } catch (e) { out.placement_roles = { threw: String(e && e.stack) }; }
try { out.sort = await sortBoard(); } catch (e) { out.sort = { threw: String(e && e.stack) }; }
try { out.sort_off = await sortBoard(true); } catch (e) { out.sort_off = { threw: String(e && e.stack) }; }
try { out.merge = await refusedMerge(); } catch (e) { out.merge = { threw: String(e && e.stack) }; }
try { out.merge3 = await threeMerge(); } catch (e) { out.merge3 = { threw: String(e && e.stack) }; }
console.log(JSON.stringify(out));
