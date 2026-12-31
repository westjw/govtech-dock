/* DRIVE THE SITE-WIDE GATE AS THE EDGE WOULD, with keys we hold.
 *
 * Imports the real root middleware - the gate has to be proven WIRED, not
 * just written - plus functions/_gate.js for its GATED and BOARDS_OPEN
 * switches. selftest runs it on a copy of functions/ with BOARDS_OPEN set
 * each way (selftest._harness_with), its CSP half too, so both positions are
 * driven whichever one is committed. Generates an
 * RSA pair, publishes its public half as the team JWKS through a fake
 * fetch, mints Access-shaped tokens with the private half, and asks. The
 * next() handed to the middleware answers text/plain, so the HTML rewrite
 * (HTMLRewriter, which node lacks) is never reached. Prints one JSON object;
 * selftest.py asserts on it. The only address in here is TLD-less. */
import { generateKeyPairSync, createSign } from "node:crypto";

const { onRequest } = await import(new URL("../functions/_middleware.js", import.meta.url));
const { GATED, BOARDS_OPEN } = await import(new URL("../functions/_gate.js", import.meta.url));
const login = await import(new URL("../functions/admin/api/login.js", import.meta.url));
const { OLD_DOMAIN, DOMAIN } = await import(new URL("../functions/_brand.js", import.meta.url));

const TEAM = "solesource-c6g-pages.cloudflareaccess.com";
const AUD = "80b769d2980cc241d0df575dd9fc1f67d68c6e23eb2e3065396e6ecac95cead9";
const b64 = (o) => Buffer.from(typeof o === "string" ? o : JSON.stringify(o)).toString("base64url");

const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = publicKey.export({ format: "jwk" });
const JWKS = { keys: [{ kty: "RSA", kid: "g1", n: jwk.n, e: jwk.e, alg: "RS256", use: "sig" }] };

function mint(claims, { key = privateKey, kid = "g1" } = {}) {
  const now = Math.floor(Date.now() / 1000);
  const payload = { aud: [AUD], iss: `https://${TEAM}`, iat: now, exp: now + 600,
                    email: "person@desk", ...claims };
  const head = b64({ alg: "RS256", kid, typ: "JWT" });
  const body = b64(payload);
  const sig = createSign("RSA-SHA256").update(`${head}.${body}`).sign(key).toString("base64url");
  return `${head}.${body}.${sig}`;
}

let certsDown = false;
globalThis.fetch = async (url) => {
  if (certsDown) throw new Error("network down");
  if (String(url).endsWith("/cdn-cgi/access/certs")) return new Response(JSON.stringify(JWKS), { status: 200 });
  return new Response("nope", { status: 404 });
};

// The site's own files, the way the edge serves them to a Function: only the
// landing page is ever asked for here (functions/_gate.js LANDING).
let landingUp = true;
const LANDING_HTML = "<!doctype html><title>landing</title><h1>LANDING-PAGE-MARKER</h1>";
const ENV = { ASSETS: { fetch: async (u) => {
  const path = new URL(String(u)).pathname;
  if (path === "/landing" && landingUp) return new Response(LANDING_HTML, { status: 200, headers: { "content-type": "text/html" } });
  return new Response("not found", { status: 404 });
} } };

async function ask(path, { host = "sledjobs.com", method = "GET", header, cookie, ctype, nextStatus = 200, body } = {}) {
  const headers = new Headers();
  if (ctype) headers.set("content-type", ctype);
  if (header) headers.set("Cf-Access-Jwt-Assertion", header);
  if (cookie) headers.set("Cookie", `other=1; CF_Authorization=${cookie}`);
  const req = new Request(`https://${host}${path}`, body === undefined ? { method, headers } : { method, headers, body });
  let reached = false;
  const res = await onRequest({ request: req, env: ENV,
    next: async () => { reached = true; return new Response("ok", { status: nextStatus, headers: { "content-type": "text/plain" } }); } });
  let text = "";
  try { text = await res.text(); } catch { text = ""; }
  return { status: res.status, reached, bodyUsed: req.bodyUsed,
           xfo: res.headers.get("x-frame-options") || "",
           fa: res.headers.get("content-security-policy") || "",
           type: res.headers.get("content-type") || "",
           robots: res.headers.get("x-robots-tag") || "",
           location: res.headers.get("location") || "",
           cache: res.headers.get("cache-control") || "",
           vary: res.headers.get("vary") || "",
           json: text.startsWith("{") ? JSON.parse(text) : null,
           body: text.slice(0, 16000) };
}

const ALIAS = "solesource-c6g.pages.dev";
const out = { gated: GATED, boards_open: BOARDS_OPEN };
// THE FRONT DOOR, open to anyone (owner, 2026-10-22): the landing page at /,
// with or without a shared link's tracking, on every hostname, and the
// files that page loads
out.front_home       = await ask("/");
out.front_head       = await ask("/", { method: "HEAD" });
out.front_utm        = await ask("/?utm_source=linkedin&utm_medium=post");
out.front_alias      = await ask("/", { host: ALIAS });
out.front_bad_token  = await ask("/", { cookie: "a.b.c" });
out.public_mascot    = await ask("/assets/mascot/svg/mascot-slide.svg");
out.public_lockup    = await ask("/assets/mascot/png/lockup-horizontal@2x.png");
out.public_favicon   = await ask("/assets/mascot/favicon/favicon-32.png");
out.public_og        = await ask("/assets/og/home.png");
// the owner's own art, the front page's holiday scene (2026-12-31)
out.public_art       = await ask("/assets/mascot/art/holiday-hall.webp");
out.public_robots    = await ask("/robots.txt");
out.public_sitemap   = await ask("/sitemap.xml");
landingUp = false;
out.front_no_landing = await ask("/");
landingUp = true;
// THE OLD NAME (owner, 2026-12-14): every request on it, or its www, goes
// to the same path and query on the site, before anything else runs; and
// the pages.dev alias and its previews answer as the site, never indexed.
// Nested, so no state of the gate counts them among the cases it lets in.
const T43_ = "t".repeat(43);
out.moved = {
  home:   await ask("/", { host: OLD_DOMAIN }),
  head:   await ask("/c/verkada", { host: OLD_DOMAIN, method: "HEAD" }),
  www:    await ask("/c/verkada?x=1&y=%20z", { host: `www.${OLD_DOMAIN}` }),
  alerts: await ask(`/alerts?t=${T43_}&stop=1`, { host: OLD_DOMAIN }),
  post:   await ask(`/api/alerts?t=${T43_}`, { host: OLD_DOMAIN, method: "POST",
                    ctype: "application/x-www-form-urlencoded", body: "List-Unsubscribe=One-Click" }),
  admin:  await ask("/admin/", { host: OLD_DOMAIN }),
  trick:  await ask("//x.example/y", { host: OLD_DOMAIN }),
  back:   await ask("/%5Cx.example", { host: OLD_DOMAIN }),
  near:   await ask("/", { host: `x${OLD_DOMAIN}` }),
  // www.sledjobs.com the same way, to the apex (2026-12-14)
  site_www:      await ask("/c/verkada?x=1&y=%20z", { host: `www.${DOMAIN}` }),
  site_www_home: await ask("/", { host: `www.${DOMAIN}` }),
  site_www_head: await ask("/?tab=jobs", { host: `www.${DOMAIN}`, method: "HEAD" }),
  site_www_post: await ask(`/api/alerts?t=${T43_}`, { host: `www.${DOMAIN}`, method: "POST",
                           ctype: "application/x-www-form-urlencoded", body: "List-Unsubscribe=One-Click" }),
  site_www_put:  await ask("/api/saved", { host: `www.${DOMAIN}`, method: "PUT", ctype: "application/json", body: "{}" }),
  site_www_trick: await ask("//x.example/y", { host: `www.${DOMAIN}` }),
  site_apex:     await ask("/c/verkada?x=1", { host: DOMAIN, cookie: mint({}) }),
  site_sub:      await ask("/", { host: `hunter.${DOMAIN}` }),
};
out.unlisted = {
  alias:   await ask("/", { host: ALIAS }),
  preview: await ask("/c/verkada", { host: `0a1b2c3d.${ALIAS}`, cookie: mint({}) }),
  refused: await ask("/?tab=jobs", { host: ALIAS }),
  site:    await ask("/c/verkada", { cookie: mint({}) }),
};
// ways in that must be shut while the boards are signed-in
out.anon_home        = await ask("/?tab=jobs");
out.anon_role        = await ask("/?role=acme::ae&utm_source=x");
out.anon_index       = await ask("/index.html");
out.anon_landing     = await ask("/landing");
out.anon_conference  = await ask("/e/gfoa-2026.html");
out.anon_logo        = await ask("/assets/logos/axon.png");
out.anon_og_other    = await ask("/assets/og/jobs.png");
out.anon_alias_page  = await ask("/c/verkada.html", { host: ALIAS });
out.anon_board_data  = await ask("/data/board.json");
out.anon_meta        = await ask("/meta-roles.json");
out.anon_head        = await ask("/c/verkada.html", { method: "HEAD" });
out.trick_public_enc = await ask("/assets/mascot/svg/..%2F..%2F..%2Fdata%2Fboard.json");
out.trick_public_dot = await ask("/assets/mascot/svg/../../../data/board.json");
out.trick_public_sub = await ask("/assets/mascot/svg/x/../../../../data/board.json");
out.trick_public_qs  = await ask("/assets/mascot/svg/mascot-slide.svg.html");
out.trick_public_post = await ask("/assets/mascot/svg/mascot-slide.svg", { method: "POST" });
// the art folder lets one kind of file through, by a plain name, and nothing
// under it: each of these misses the rule by one thing (its kind, its end, a
// folder, a dot or a %-escape in the name - %2D is a hyphen, which the
// middleware does not count as a disguised path, so only the name's closed
// character set refuses it)
out.trick_art_type   = await ask("/assets/mascot/art/holiday-hall.png");
out.trick_art_suffix = await ask("/assets/mascot/art/holiday-hall.webp.html");
out.trick_art_nested = await ask("/assets/mascot/art/x/holiday-hall.webp");
out.trick_art_dot    = await ask("/assets/mascot/art/holiday.hall.webp");
out.trick_art_pct    = await ask("/assets/mascot/art/holiday%2Dhall.webp");
out.trick_front_post = await ask("/", { method: "POST" });
out.trick_front_path = await ask("//");
out.front_mailchimp  = await ask("/?mc_cid=abc&mc_eid=def");
out.anon_api_post    = await ask("/api/alerts", { method: "POST" });
out.anon_api_get     = await ask("/api/claim?t=x");
out.anon_admin_file  = await ask("/admin/users.json", { host: ALIAS });
// THE ONE SHAPE THAT PASSES while gated: a mail client's one-click
// unsubscribe (RFC 8058) - and every near miss stays shut
const T43 = "t".repeat(43);
const FORM = "application/x-www-form-urlencoded";
out.oneclick_form      = await ask(`/api/alerts?t=${T43}`, { method: "POST", ctype: FORM });
out.oneclick_multipart = await ask(`/api/alerts?t=${T43}`, { method: "POST", ctype: "Multipart/Form-Data; boundary=x" });
out.oneclick_json      = await ask(`/api/alerts?t=${T43}`, { method: "POST", ctype: "application/json" });
out.oneclick_no_token  = await ask("/api/alerts", { method: "POST", ctype: FORM });
out.oneclick_bad_token = await ask("/api/alerts?t=short", { method: "POST", ctype: FORM });
out.oneclick_get       = await ask(`/api/alerts?t=${T43}`, { ctype: FORM });
out.oneclick_elsewhere = await ask(`/api/claim?t=${T43}`, { method: "POST", ctype: FORM });
// A SUBSCRIBER'S OWN LINK, with no sign-in: the token pages and the token
// actions pass; a new subscription and every near miss stay shut
const JSONT = "application/json";
out.sub_page         = await ask(`/alerts?t=${T43}&stop=1`);
out.sub_page_html    = await ask(`/alerts.html?t=${T43}`);
out.sub_api_get      = await ask(`/api/alerts?t=${T43}`);
out.sub_stop         = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "stop", token: T43 }) });
out.sub_confirm      = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "confirm", token: T43 }) });
out.sub_page_none    = await ask("/alerts");
out.sub_page_bad     = await ask("/alerts?t=short");
out.sub_api_get_bad  = await ask("/api/alerts?t=short");
out.sub_subscribe    = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "subscribe", email: "x@desk" }) });
out.sub_subscribe_t  = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "subscribe", token: T43 }) });
out.sub_bad_token    = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "stop", token: "short" }) });
out.sub_odd_action   = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "export", token: T43 }) });
out.sub_text_body    = await ask("/api/alerts", { method: "POST", ctype: "text/plain", body: JSON.stringify({ action: "stop", token: T43 }) });
out.sub_array        = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: JSON.stringify([{ action: "stop", token: T43 }]) });
out.sub_garbled      = await ask("/api/alerts", { method: "POST", ctype: JSONT, body: "{not json" });
out.sub_elsewhere    = await ask("/api/claim", { method: "POST", ctype: JSONT, body: JSON.stringify({ action: "stop", token: T43 }) });
out.sub_other_page   = await ask(`/claim?t=${T43}`);
out.public_sectors   = await ask("/data/sectors.json");
out.anon_names       = await ask("/data/company-names.json");
out.trick_slash      = await ask("/admin/api/login/");
out.trick_case       = await ask("/admin/api/LOGIN");
out.trick_encoded    = await ask("/%61dmin/api/login");
out.trick_double     = await ask("//admin/api/login");
out.trick_dotdot     = await ask("/admin/api/whoami/../../data/board.json");
// LAUNCH, OPTION C (functions/_gate.js BOARDS_OPEN): what a visitor with no
// sign-in may read once the boards open, and the doors that keep their
// sign-in either way. Shut while the boards are signed-in, like every case
// above; selftest holds each to the switch it was asked under.
out.board_company     = await ask("/c/verkada");
out.board_state       = await ask("/s/tx");
out.board_state_html  = await ask("/s/tx.html");
out.board_conf_ics    = await ask("/e/gfoa-2026.ics");
out.board_calendar    = await ask("/cal/public-safety.ics");
out.board_all_ics     = await ask("/conferences.ics");
out.board_feed        = await ask("/feed.xml");
out.board_detail      = await ask("/data/detail/axon.json");
out.board_jd          = await ask("/data/jd/axon.json");
out.board_logo_svg    = await ask("/assets/logos/axon.svg");
out.board_utm_role    = await ask("/?role=acme::ae&utm_source=x", { host: ALIAS });
out.still_claim       = await ask("/claim?co=acme");
out.still_claim_alias = await ask("/claim", { host: ALIAS });
out.still_alerts_co   = await ask("/alerts?company=acme");
out.still_beta        = await ask("/beta/");
out.still_admin       = await ask("/admin/");
out.still_me          = await ask("/api/me");
out.still_saved       = await ask("/api/saved");
out.still_rate        = await ask("/api/rate?tags=x");
out.still_jh          = await ask("/api/jh/board-role?id=acme::ae");
out.still_logo_review = await ask("/assets/logos/review/axon.png");
out.still_diff        = await ask("/data/latest_diff.json");
out.still_brand_data  = await ask("/data/brand.json");
out.still_users       = await ask("/admin/users.json");
out.still_dotfile     = await ask("/c/.env");
out.still_enc_company = await ask("/c/verk%61da");
out.still_nested      = await ask("/data/detail/x/axon.json");
out.still_jd_nested   = await ask("/data/jd/x/axon.json");
out.still_jd_tmp      = await ask("/data/jd/axon.json.tmp");
out.still_board_post  = await ask("/data/board.json", { method: "POST" });
out.still_company_post = await ask("/c/verkada", { method: "POST" });
out.still_og_json     = await ask("/assets/og/cards.json");
out.still_meta_csp    = await ask("/meta-csp.json");
out.expired          = await ask("/?tab=jobs", { header: mint({ exp: Math.floor(Date.now() / 1000) - 5 }) });
out.wrong_aud        = await ask("/?tab=jobs", { header: mint({ aud: ["someone-elses-app"] }) });
out.wrong_iss        = await ask("/?tab=jobs", { header: mint({ iss: "https://evil.example" }) });
out.unknown_kid      = await ask("/?tab=jobs", { header: mint({}, { kid: "g9" }) });
out.forged_sig       = await ask("/?tab=jobs", { header: mint({}, { key: other.privateKey }) });
out.garbage          = await ask("/?tab=jobs", { cookie: "a.b.c" });
out.xss              = await ask('/"><script>alert(1)</script>?q="><img src=x onerror=alert(1)>');
// the two paths that stay open, and signed-in people
out.login_open       = await ask("/admin/api/login?to=/");
out.whoami_open      = await ask("/admin/api/whoami", { host: ALIAS });
out.valid_header     = await ask("/", { header: mint({}) });
out.valid_tab        = await ask("/?tab=companies", { cookie: mint({}) });
out.valid_cookie     = await ask("/c/verkada.html", { host: ALIAS, cookie: mint({}) });
out.valid_api_post   = await ask("/api/alerts", { method: "POST", cookie: mint({}) });
// keys down: a fresh kid forces a refetch, and the gate must not open
certsDown = true;
out.certs_down       = await ask("/?tab=jobs", { header: mint({}, { kid: "g2" }) });
out.certs_down_api   = await ask("/api/alerts", { method: "POST", header: mint({}, { kid: "g3" }) });
out.certs_down_home  = await ask("/", { header: mint({}, { kid: "g4" }) });

// The sign-in link every refused visitor is sent to must only ever send them
// back to this site. Each `to` is resolved the way a browser resolves the
// Location it gets: tabs and newlines stripped, then parsed against the page.
const ORIGIN = "https://sledjobs.com";
async function landing(to) {
  const req = new Request(`${ORIGIN}/admin/api/login?to=${to}`);
  const res = await login.onRequestGet({ request: req });
  const loc = res.headers.get("location") || "";
  const resolved = new URL(loc.replace(/[\t\n\r]/g, ""), `${ORIGIN}/admin/api/login`);
  return { to, status: res.status, location: loc, origin: resolved.origin, path: resolved.pathname + resolved.search };
}
out.login_redirects = [];
for (const to of ["/%09/x.example", "/.//x.example", "/./%09/x.example", "//x.example",
                  "/%2F%2Fx.example", "/%5Cx.example", "https://x.example/", "/%0A/x.example",
                  "%20/x.example", "/%7F/x.example", "javascript:alert(1)"]) {
  out.login_redirects.push(await landing(to));
}
out.login_keeps_path = await landing(encodeURIComponent("/c/verkada.html?tab=jobs"));
// "CONTINUE WITH GOOGLE" (owner, 2026-11-02). /signin/google passes the gate
// signed out, like every sign-in path. With no Google client set up (no env
// here) it sends a person to the email sign-in, /signin, with a `to` that
// stays on this site; signin_harness drives it set up. Both pages are drawn
// both ways: what a visitor sees with GOOGLE false and true (DEPLOY.md §3d).
const google = await import(new URL("../functions/signin/google.js", import.meta.url));
const gatemod = await import(new URL("../functions/_gate.js", import.meta.url));
const { readFileSync } = await import("node:fs");
out.google_flag = gatemod.GOOGLE;
out.google_open = await ask("/signin/google?to=%2F");
out.google_open_alias = await ask("/signin/google?to=%2F", { host: ALIAS });
async function viaGoogle(to) {
  const res = await google.onRequestGet({ request: new Request(`${ORIGIN}/signin/google?to=${to}`) });
  const loc = res.headers.get("location") || "";
  const first = new URL(loc.replace(/[\t\n\r]/g, ""), `${ORIGIN}/signin/google`);
  const inner = first.searchParams.get("to") || "";
  const last = new URL(inner.replace(/[\t\n\r]/g, ""), `${ORIGIN}/signin`);
  return { to, status: res.status, location: loc, origin: first.origin, path: first.pathname,
           inner, inner_origin: last.origin };
}
out.google_redirects = [];
for (const to of ["/%09/x.example", "/.//x.example", "/./%09/x.example", "//x.example",
                  "/%2F%2Fx.example", "/%5Cx.example", "https://x.example/", "/%0A/x.example",
                  "%20/x.example", "/%7F/x.example", "javascript:alert(1)"]) {
  out.google_redirects.push(await viaGoogle(to));
}
out.google_keeps_path = await viaGoogle(encodeURIComponent("/c/verkada.html?tab=jobs"));
const landingSrc = readFileSync(new URL("../landing.html", import.meta.url), "utf8");
out.landing_on = gatemod.signinBlocks(landingSrc, true);
out.landing_off = gatemod.signinBlocks(landingSrc, false);
const drawn = (g) => gatemod.holdingPage(new URL(`${ORIGIN}/c/verkada.html?tab=jobs`), 403,
                                         "line", undefined, g).text();
out.holding_on = await drawn(true);
out.holding_off = await drawn(false);
// A ROLE PAGE, DRAWN: which head handlers the middleware attaches. node has no
// HTMLRewriter, so a stub records them; the role index answers through ASSETS
// with a role that carries every markup field.
{
  const attached = [];
  globalThis.HTMLRewriter = class {
    on(sel, h) { attached.push(`${sel}:${h && h.constructor ? h.constructor.name : "?"}`); return this; }
    transform(res) { return res; }
  };
  const roles = { roles: { "acme::ae": { t: "Account Executive", c: "Acme", w: "Austin, TX",
    ld: 1, pd: "2026-10-01", st: "TX", ci: "Austin" } } };
  const req = new Request("https://sledjobs.com/?role=acme::ae",
    { headers: { Cookie: `CF_Authorization=${mint({})}` } });
  const res = await onRequest({ request: req,
    env: { ASSETS: { fetch: async () => new Response(JSON.stringify(roles), { status: 200 }) } },
    next: async () => new Response("<html><head></head></html>",
      { status: 200, headers: { "content-type": "text/html" } }) });
  out.role_head = { status: res.status, attached };
  delete globalThis.HTMLRewriter;
}
// FRAME PROTECTION comes from the middleware itself, on every spelling of the
// two token pages, and nowhere else (the board may be embedded)
// BROWSER CACHING on images and the board's data, and nowhere else
out.caching = {};
for (const p of ["/assets/logos/axon.png", "/assets/mascot/svg/mascot-stand.svg",
                 "/data/board.json", "/data/detail/axon.json", "/data/jd/axon.json", "/", "/alerts",
                 "/data/companies.json", "/assets/logos/axon.png.html"]) {
  out.caching[p] = (await ask(p, { cookie: mint({}) })).cache;
}
out.caching_refused = (await ask("/assets/logos/axon.png")).cache;
out.caching_missing = (await ask("/assets/logos/nope.png", { cookie: mint({}), nextStatus: 404 })).cache;
out.caching_post = (await ask("/data/board.json", { cookie: mint({}), method: "POST" })).cache;
// AN /admin SPELLED ANOTHER WAY never reaches the asset server, which would
// decode it past the admin door (review, 2026-10-09)
out.disguised = {};
for (const p of ["/%61dmin/data.json", "/admin%2Fdata.json", "//admin/data.json",
                 "/ADMIN/data.json", "/%41dmin/", "/x%2F..%2Fadmin/data.json", "/.%2Fadmin/data.json",
                 "/%2E%2Fadmin/data.json", "/c/..%5Cadmin/x", "/c/a%2Fb",
                 "/admin/data.json", "/administration", "/c/admin-co"]) {
  out.disguised[p] = await ask(p, { cookie: mint({}) });
}
out.frames = {};
for (const p of ["/alerts", "/alerts.html", "/claim", "/claim.html", "/claim?t=abc",
                 "/%61lerts", "/cl%61im.html", "/", "/c/verkada.html"]) {
  out.frames[p] = await ask(p, { cookie: mint({}) });
}
/* THE CONTENT SECURITY POLICY, carried. Only when selftest hands over a built
 * manifest (CSP_MANIFEST=<public>/meta-csp.json): HTML responses through the
 * REAL middleware, a fake ASSETS serving that manifest, every spelling of
 * every kind of page, and the failures that must never cost a page. */
if (process.env.CSP_MANIFEST) {
  const { readFileSync } = await import("node:fs");
  const csp = await import(new URL("../functions/_csp.js", import.meta.url));
  const real = readFileSync(process.env.CSP_MANIFEST, "utf8");
  // node has no HTMLRewriter; the head rewrite keeps the response's headers,
  // which is all this section asks about
  globalThis.HTMLRewriter = class { on() { return this; } transform(r) { return r; } };
  let serve = () => new Response(real, { status: 200 });
  const env = { ASSETS: { fetch: async (u) => (String(u).endsWith("/meta-csp.json") ? serve() : new Response("{}", { status: 200 })) } };
  async function askHtml(path, { host = "sledjobs.com", signed = true, type = "text/html; charset=utf-8" } = {}) {
    const headers = new Headers();
    if (signed) headers.set("Cookie", `CF_Authorization=${mint({})}`);
    const req = new Request(`https://${host}${path}`, { headers });
    const res = await onRequest({ request: req, env,
      next: async () => new Response("<!doctype html><p>page</p>", { status: 200, headers: { "content-type": type } }) });
    return { status: res.status, body: await res.text(),
             enforce: res.headers.get("content-security-policy") || "",
             report: res.headers.get("content-security-policy-report-only") || "",
             xfo: res.headers.get("x-frame-options") || "" };
  }
  const C = { mode: csp.CSP_MODE, pages: {} };
  for (const p of JSON.parse(process.env.CSP_PATHS || "[]")) C.pages[p] = await askHtml(p);
  C.home_twice = [await askHtml("/"), await askHtml("/")].map((r) => r.report || r.enforce);
  // another host the site answers on (www now redirects): the challenge path follows it
  C.other_host = await askHtml("/", { host: "solesource-c6g.pages.dev" });
  C.alias = await askHtml("/c/verkada", { host: "solesource-c6g.pages.dev" });
  C.holding = await askHtml("/?tab=jobs", { signed: false });
  C.landing = await askHtml("/", { signed: false });
  C.holding_alerts = await askHtml("/alerts", { signed: false });
  C.plain = await askHtml("/", { type: "text/plain" });
  C.alerts = await askHtml("/alerts");
  C.admin = await askHtml("/admin/");
  // enforce mode, through secure() itself, on a framed page and an open one
  const enforce = async (path) => {
    const r = await csp.secure(new Response("<p>x</p>", { headers: { "content-type": "text/html" } }),
      new Request(`https://sledjobs.com${path}`), env, { mode: "enforce" });
    return { enforce: r.headers.get("content-security-policy") || "",
             report: r.headers.get("content-security-policy-report-only") || "" };
  };
  // a 304 the asset server built bare, with the _headers frame line on it
  const ask304 = async (path) => {
    const req = new Request(`https://sledjobs.com${path}`, { headers: { Cookie: `CF_Authorization=${mint({})}`, "If-None-Match": '"v1"' } });
    const res = await onRequest({ request: req, env, next: async () => new Response(null, { status: 304,
      headers: { etag: '"v1"', "content-security-policy": "frame-ancestors 'none'", "x-frame-options": "DENY" } }) });
    return { status: res.status, enforce: res.headers.get("content-security-policy") || "",
             report: res.headers.get("content-security-policy-report-only") || "" };
  };
  C.r304 = { "/alerts": await ask304("/alerts"), "/claim?t=x": await ask304("/claim?t=x"),
             "/admin/": await ask304("/admin/"), "/": await ask304("/") };
  // enforce mode: a 304 for a page carries the enforced policy, a file's none
  const e304 = async (path) => {
    const r = await csp.secure(new Response(null, { status: 304, headers: { "content-security-policy": "frame-ancestors 'none'" } }),
      new Request(`https://sledjobs.com${path}`), env, { mode: "enforce" });
    return { status: r.status, enforce: r.headers.get("content-security-policy") || "",
             report: r.headers.get("content-security-policy-report-only") || "" };
  };
  C.r304_enforce = { "/alerts": await e304("/alerts"), "/admin/": await e304("/admin/"),
                     "/": await e304("/"), "/c/verkada": await e304("/c/verkada") };
  C.r304_enforce_files = { "/assets/logos/x.png": await e304("/assets/logos/x.png"),
                           "/data/board.json": await e304("/data/board.json"),
                           "/assets/logos/x.svg": await e304("/assets/logos/x.svg") };
  C.svg = await (async () => {
    const req = new Request("https://sledjobs.com/assets/logos/x.svg", { headers: { Cookie: `CF_Authorization=${mint({})}` } });
    const res = await onRequest({ request: req, env, next: async () => new Response("<svg/>", { status: 200, headers: { "content-type": "image/svg+xml" } }) });
    return { status: res.status, enforce: res.headers.get("content-security-policy") || "" };
  })();
  C.enforce_alerts = await enforce("/alerts");
  C.enforce_home = await enforce("/");
  // a manifest that cannot be read never costs a page
  C.broken = {};
  for (const [label, fn] of [["missing", () => new Response("no", { status: 404 })],
                             ["garbled", () => new Response("{not json", { status: 200 })],
                             ["no_placeholder", () => new Response(JSON.stringify({ routes: [["app", "^/$"]], policies: { app: "default-src 'none'" } }), { status: 200 })],
                             ["throws", () => { throw new Error("assets down"); }]]) {
    csp._reset();
    serve = fn;
    C.broken[label] = { home: await askHtml("/"), alerts: await askHtml("/alerts") };
  }
  csp._reset();
  serve = () => new Response(real, { status: 200 });
  /* VISITOR COUNTS (counted()): with a beacon token, which pages get the
   * beacon. A rewriter that does what the real one does for a body append. */
  globalThis.HTMLRewriter = class {
    constructor() { this.h = []; }
    on(sel, h) { if (sel === "body") this.h.push(h); return this; }
    transform(r) {
      const hs = this.h;
      return new Response(new ReadableStream({ async start(c) {
        let t = await r.text(), add = "";
        for (const h of hs) h.element({ append: (x) => { add += x; } });
        c.enqueue(new TextEncoder().encode(t.includes("</body>") ? t.replace("</body>", add + "</body>") : t + add));
        c.close();
      } }), r);
    }
  };
  const TOKEN = "0123456789abcdef0123456789abcdef";
  const counted = async (path, { signed = true, token = TOKEN, method = "GET", status = 200 } = {}) => {
    const headers = new Headers();
    if (signed) headers.set("Cookie", `CF_Authorization=${mint({})}`);
    const req = new Request(`https://sledjobs.com${path}`, { headers, method });
    const res = await onRequest({ request: req, env: { ...env, CF_BEACON_TOKEN: token },
      next: async () => new Response("<!doctype html><body><p>page</p></body>", { status,
        headers: { "content-type": "text/html; charset=utf-8" } }) });
    const body = method === "HEAD" ? "" : await res.text();
    return { status: res.status, beacons: body.split("static.cloudflareinsights.com/beacon.min.js").length - 1,
             token: body.includes(`"token": "${token}"`), at_end: /<\/script><\/body>/.test(body) };
  };
  C.counted = {
    board: await counted("/"), role: await counted("/?role=acme::ae"), company: await counted("/c/verkada"),
    state: await counted("/s/tx"), conference: await counted("/e/gfoa-2026"), front: await counted("/", { signed: false }),
    alerts: await counted("/alerts"), alerts_token: await counted("/alerts?t=" + "t".repeat(43), { signed: false }),
    claim: await counted("/claim?co=acme"), signin: await counted("/signin", { signed: false }),
    admin: await counted("/admin/"), beta: await counted("/beta/"),
    // Job Hunter's sign-in hand-off: a 200 page carrying a one-time code
    oidc: await counted("/oidc/authorize?r=" + "r".repeat(22)), oidc_anon: await counted("/oidc/authorize", { signed: false }),
    card: await counted("/claim?co=acme", { signed: false }), missing: await counted("/nope", { status: 404 }),
    // a visitor with no sign-in on the boards: the sign-in card (no beacon)
    // until BOARDS_OPEN, the board itself (counted) once it is true
    board_anon: await counted("/?tab=jobs", { signed: false }), company_anon: await counted("/c/verkada", { signed: false }),
    head: await counted("/", { method: "HEAD" }),
    unset: await counted("/", { token: "" }), short: await counted("/", { token: TOKEN.slice(1) }),
    quoted: await counted("/", { token: `${TOKEN.slice(2)}'"` }), spaced: await counted("/", { token: ` ${TOKEN} ` }),
  };
  out.csp = C;
  delete globalThis.HTMLRewriter;
}
console.log(JSON.stringify(out));
