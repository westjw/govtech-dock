/* DRIVE THE SIGN-IN BOT CHECK (Cloudflare Turnstile, owner 2026-12-11) as
 * a browser and the edge would.
 *
 * Imports the real modules - the root middleware (gate, theme and policy),
 * /signin, POST /signin/email, the policy reader - and runs them with an
 * in-memory KV, a stub Resend and a stub Siteverify, both reached through a
 * fake fetch that records what was asked. The policy manifest is the one
 * scripts/csp.py builds (selftest writes it and passes its path as
 * TS_MANIFEST), so the policies here are the real ones. Prints one JSON
 * object; selftest.py check_the_bot_check_guards_the_sign_in_email_once_both_values_are_set
 * asserts on it. The site key and secret below are made-up stand-ins, not
 * Cloudflare values; the only addresses are RFC 2606 ones.
 */
import { readFileSync } from "node:fs";

const M = (p) => import(new URL(`../functions/${p}`, import.meta.url));
const { onRequest } = await M("_middleware.js");
const page = await M("signin/index.js");
const email = await M("signin/email.js");
const csp = await M("_csp.js");
const T = await M("_turnstile.js");
const { BOARDS_OPEN } = await M("_gate.js");
// THE GATE'S CARD IS ASKED FOR AT A DOOR THAT KEEPS ITS SIGN-IN: the board
// itself until launch, and once BOARDS_OPEN lets anyone read the board
// (option C, 2026-12-11) a door it leaves signed-in, as signin_harness does.
// Asked at the board with the switch on, the gate let it through to the
// page rewrite, which needs the edge's HTMLRewriter, and the harness died
// (final review, 2026-12-14). selftest runs this on a copy of functions/
// with the switch each way (selftest._harness_with) and checks each run.
const SHUT = BOARDS_OPEN ? "/claim?co=acme" : "/?tab=jobs";

const MANIFEST = readFileSync(process.env.TS_MANIFEST, "utf8");
const SECRET = "x".repeat(40) + "-harness-secret";
const KEY = "harness-site-key-not-real";
const TS_SECRET = "harness-turnstile-secret-not-real";

/* --- the world ----------------------------------------------------------- */
let mails = [], verifies = [];
/* what Siteverify answers next: a JSON body, a status, or "throw" */
let answer = { status: 200, body: { success: true, action: "signin", hostname: "sledjobs.com" } };
globalThis.fetch = async (url, init = {}) => {
  const u = String(url);
  if (u === "https://api.resend.com/emails") {
    mails.push(JSON.parse(init.body));
    return new Response("{}", { status: 200 });
  }
  if (u === T.SITEVERIFY) {
    verifies.push({ method: init.method, form: Object.fromEntries(new URLSearchParams(String(init.body))),
                    ctype: new Headers(init.headers).get("content-type"),
                    signal: !!init.signal && typeof init.signal.aborted === "boolean" });
    if (answer === "throw") throw new TypeError("network error");
    if (answer.raw !== undefined) return new Response(answer.raw, { status: answer.status });
    return new Response(JSON.stringify(answer.body), { status: answer.status,
      headers: { "content-type": "application/json" } });
  }
  return new Response("nope", { status: 404 });
};
let kvWrites = 0, kvReads = 0;
function kv() {
  const m = new Map();
  return { m,
    get: async (k) => { kvReads++; return m.has(k) ? m.get(k) : null; },
    delete: async (k) => { m.delete(k); },
    put: async (k, v) => { kvWrites++; m.set(k, v); } };
}
const assets = { fetch: async (u) => {
  const p = new URL(String(u)).pathname;
  if (p === "/meta-csp.json") return new Response(MANIFEST, { status: 200, headers: { "content-type": "application/json" } });
  if (p === "/landing") return new Response("<h1>LANDING</h1>", { status: 200, headers: { "content-type": "text/html" } });
  return new Response("no", { status: 404 });
} };
const envOf = (extra = {}) => ({ SESSION_SECRET: SECRET, RESEND_KEY: "re_test", ALERTS: kv(), ASSETS: assets, ...extra });
const ON = { TURNSTILE_SITE_KEY: KEY, TURNSTILE_SECRET: TS_SECRET };

/* --- a browser ----------------------------------------------------------- */
function req(path, { method = "GET", host = "sledjobs.com", cookies = {}, origin = "same", form, ip = "198.51.100.7" } = {}) {
  const hd = new Headers();
  const jar = Object.entries(cookies).map(([k, v]) => `${k}=${v}`);
  if (jar.length) hd.set("Cookie", jar.join("; "));
  if (origin === "same") { hd.set("Origin", `https://${host}`); hd.set("Sec-Fetch-Site", "same-origin"); }
  else if (origin) { hd.set("Origin", origin); hd.set("Sec-Fetch-Site", "cross-site"); }
  hd.set("cf-connecting-ip", ip);
  let body;
  if (form) { hd.set("content-type", "application/x-www-form-urlencoded"); body = new URLSearchParams(form).toString(); }
  return new Request(`https://${host}${path}`, { method, headers: hd, body });
}
async function see(res) {
  const set = res.headers.getSetCookie ? res.headers.getSetCookie() : [];
  let body = "";
  try { body = await res.text(); } catch { body = ""; }
  const meta = (body.match(/<meta name="referrer" content="([^"]*)">/) || [])[1] || "";
  const div = (body.match(/<div class="cf-turnstile"[^>]*>/g) || []);
  return { status: res.status, location: res.headers.get("location") || "", pending: set.some((c) => c.startsWith("__Host-sj_pending=")),
           referrer: res.headers.get("referrer-policy") || "", meta,
           csp: res.headers.get("content-security-policy") || "",
           scripts: (body.match(/<script\b[^>]*>/gi) || []), widgets: div,
           widget_in_form: /<form method="post" action="\/signin\/email">[\s\S]*?<div class="cf-turnstile"[\s\S]*?<button class="btn" type="submit">[\s\S]*?<\/form>/.test(body),
           kept_email: body.includes('value="jane@example.org"'),
           note: ((body.match(/<p class="note" role="alert">([^<]*)<\/p>/) || [])[1] || ""),
           body: body.slice(0, 8000) };
}
/* through the real middleware: the gate, the theme, the policy */
async function viaMw(path, env, { cookies = {}, method = "GET", form, handler, origin } = {}) {
  const r = req(path, { method, cookies, form, origin: origin !== undefined ? origin : (method === "GET" ? null : "same") });
  const res = await onRequest({ request: r, env, data: {},
    next: async () => (handler ? handler({ request: r, env }) : new Response("board", { status: 200, headers: { "content-type": "text/html" } })) });
  return see(res);
}
/* POST /signin/email directly, counting what it spent */
async function ask(env, form, opts = {}) {
  const m0 = mails.length, v0 = verifies.length, w0 = kvWrites, r0 = kvReads;
  const r = await see(await email.onRequestPost({ request: req("/signin/email", { method: "POST", form, ...opts }), env }));
  return { ...r, mailed: mails.length - m0, verified: verifies.length - v0, writes: kvWrites - w0, reads: kvReads - r0,
           asked: verifies.length > v0 ? verifies[verifies.length - 1] : null };
}
const good = { email: "jane@example.org", to: "/?tab=jobs", [T.FIELD]: "tok-" + "a".repeat(40) };
const out = { boards_open: BOARDS_OPEN, door: SHUT,
              keys: { field: T.FIELD, action: T.ACTION, origin: T.ORIGIN, script: T.SCRIPT, referrer: T.REFERRER } };

/* --- OFF: neither value, or only one of them: exactly as before ---------- */
out.off = {};
for (const [name, extra] of [["neither", {}], ["site_key_only", { TURNSTILE_SITE_KEY: KEY }],
                             ["secret_only", { TURNSTILE_SECRET: TS_SECRET }], ["blank", { TURNSTILE_SITE_KEY: " ", TURNSTILE_SECRET: TS_SECRET }]]) {
  const env = envOf(extra);
  answer = { status: 200, body: { success: false, "error-codes": ["invalid-input-response"] } };
  const pg = await viaMw("/signin?to=%2F%3Ftab%3Djobs", env, { handler: page.onRequestGet });
  const card = await viaMw(SHUT, env);
  const sent = await ask(env, { email: "jane@example.org", to: "/?tab=jobs" });
  const bad = await viaMw("/signin/email", env, { method: "POST", form: { email: "nope", to: "/" }, handler: email.onRequestPost });
  out.off[name] = { page: pg, card, sent, bad,
    signin_policy: await csp.policyFor(req("/signin", { origin: null }), env),
    holding_policy: await csp.policyFor(req(SHUT, { origin: null }), env, { holding: true }) };
}
/* the same page drawn by the builder with no key and with an empty one: the
 * bytes before this change (emailForm with no third argument) */
{
  const { signinForm } = await M("_signin_page.js");
  const { emailForm } = await M("_card.js");
  out.off_same_bytes = (await signinForm("/", {}).text()) === (await signinForm("/", { turnstile: "" }).text())
    && emailForm("/x", "a@example.org") === emailForm("/x", "a@example.org", T.widget(""));
}

/* --- ON: both values set -------------------------------------------------- */
{
  const env = envOf(ON);
  answer = { status: 200, body: { success: true, action: "signin", hostname: "sledjobs.com" } };
  out.on = {
    page_dark: await viaMw("/signin?to=%2F%3Ftab%3Djobs", env, { handler: page.onRequestGet }),
    page_light: await viaMw("/signin?to=%2F%3Ftab%3Djobs", env, { cookies: { "sled-theme": "light" }, handler: page.onRequestGet }),
    card_dark: await viaMw(SHUT, env),
    card_light: await viaMw(SHUT, env, { cookies: { "sled-theme": "light" } }),
    landing: await viaMw("/", env),
    signin_policy: await csp.policyFor(req("/signin", { origin: null }), env),
    holding_policy: await csp.policyFor(req(SHUT, { origin: null }), env, { holding: true }),
    others: {},
  };
  // every other kind of page keeps the manifest's policy, the check on or not
  for (const p of ["/", "/alerts", "/claim", "/c/acme.html", "/e/x.html", "/beta/", "/admin/", "/landing", "/no-such-page"]) {
    out.on.others[p] = { on: await csp.policyFor(req(p, { origin: null }), env),
                         off: await csp.policyFor(req(p, { origin: null }), envOf()) };
  }
  // the card off the site's own address links to the site: no form, no widget
  {
    const r = req(SHUT, { origin: null, host: "www.sledjobs.com" });
    const res = await onRequest({ request: r, env, data: {}, next: async () => new Response("board") });
    out.on.card_www = await see(res);
  }

  // the email: refused before anything is read, spent or sent
  out.on.no_token = await ask(env, { email: "jane@example.org", to: "/?tab=jobs" });
  out.on.empty_token = await ask(env, { ...good, [T.FIELD]: "" });
  out.on.long_token = await ask(env, { ...good, [T.FIELD]: "a".repeat(T.MAX_TOKEN + 1) });
  out.on.bad_address = await ask(env, { ...good, email: "nope" });
  out.on.cross_site = await ask(env, good, { origin: "https://evil.example" });
  const answers = {
    failed: { status: 200, body: { success: false, "error-codes": ["invalid-input-response"] } },
    expired: { status: 200, body: { success: false, "error-codes": ["timeout-or-duplicate"] } },
    wrong_action: { status: 200, body: { success: true, action: "login", hostname: "sledjobs.com" } },
    no_action: { status: 200, body: { success: true, hostname: "sledjobs.com" } },
    wrong_host: { status: 200, body: { success: true, action: "signin", hostname: "evil.example" } },
    no_host: { status: 200, body: { success: true, action: "signin" } },
    truthy_not_true: { status: 200, body: { success: "true", action: "signin", hostname: "sledjobs.com" } },
    bad_secret: { status: 200, body: { success: false, "error-codes": ["invalid-input-secret"] } },
    internal: { status: 200, body: { success: false, "error-codes": ["internal-error"] } },
    status_500: { status: 500, body: { success: true, action: "signin", hostname: "sledjobs.com" } },
    not_json: { status: 200, raw: "<html>oops</html>" },
    json_null: { status: 200, raw: "null" },
    unreachable: "throw",
  };
  out.on.refused = {};
  for (const [k, a] of Object.entries(answers)) {
    answer = a;
    out.on.refused[k] = await ask(env, good);
  }
  // a passed token sends the email, and Siteverify was asked properly
  answer = { status: 200, body: { success: true, action: "signin", hostname: "sledjobs.com" } };
  out.on.passed = await ask(env, good);
  // a refusal through the middleware: the form again, the widget in it, in the theme
  answer = { status: 200, body: { success: false, "error-codes": ["invalid-input-response"] } };
  out.on.refusal_page = await viaMw("/signin/email", env, { method: "POST", form: good, handler: email.onRequestPost,
                                                           cookies: { "sled-theme": "light" } });
  // the day's allowance still counts after the check: the third of two is refused
  {
    const capped = envOf({ ...ON, SIGNIN_MAILS_PER_DAY: "2" });
    answer = { status: 200, body: { success: true, action: "signin", hostname: "sledjobs.com" } };
    const rows = [];
    for (const [i, a] of ["a", "b", "c"].entries()) {
      rows.push(await ask(capped, { ...good, email: `${a}@example.org` }, { ip: `198.51.100.${20 + i}` }));
    }
    out.on.cap = rows.map((r) => ({ status: r.status, mailed: r.mailed, verified: r.verified }));
  }
  // a local preview: the host the form posted to is the one the token must name
  {
    answer = { status: 200, body: { success: true, action: "signin", hostname: "localhost" } };
    const r = await see(await email.onRequestPost({ request: req("/signin/email", { method: "POST", form: good, host: "localhost:8788" }), env }));
    out.on.local_preview = { status: r.status };
  }
}
out.mails_total = mails.length;
console.log(JSON.stringify(out));
