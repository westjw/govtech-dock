/* THE FRONT DOOR IS PUBLIC; THE BOARDS ARE SIGNED-IN (owner, 2026-10-22).
 *
 * "We need a better landing page, accessing the job, company, and
 * conference boards should be sign in", and anyone may sign in, free (an
 * email and a one-time code). So a visitor with no sign-in who asks for the
 * site's front door, /, gets the landing page (landing.html, no script,
 * nothing of the board's), and the files that page loads - the brand's own
 * art and its share image - are served to anyone. Everything else stays
 * exactly as gated as before: every board page, every company and
 * conference page, every data file and endpoint. A signed-in person at /
 * gets the boards, so one address serves both. The admin door now checks a
 * ROLE as well as a sign-in (functions/_roles.js), because a sign-in no
 * longer means the owner listed you.
 *
 * Before 2026-10-22 the whole site was signed-in only, and the rest of this
 * note is that history, still true of every path but the front door:
 *
 * THE WHOLE SITE IS SIGNED-IN ONLY UNTIL LAUNCH.
 *
 * The owner decided on 2026-10-05 that SLED JOBS stays private until it is
 * ready to go live: 15 companies on the board had no website, and the rule
 * since 2026-10-04 is that nothing is published without one. Cloudflare
 * Access is the main door - the existing /admin application, widened to the
 * whole of each hostname (DEPLOY.md, "Signed-in only until launch"). This is
 * the same door in code, for the reason functions/admin/_middleware.js
 * exists: Access never covered the *.pages.dev alias, and on 2026-09-25 that
 * alias served /admin to anyone while sledjobs.com asked for a sign-in. A
 * gate that only Access enforces is one hostname away from open.
 *
 * It runs first in functions/_middleware.js, so it stands in front of every
 * page, every data file and every endpoint the project serves, on every
 * hostname. It checks the same thing the /admin door checks - a VERIFIED
 * Access token for the same application (functions/_access.js) - and fails
 * closed the same three ways: no token is 403, a token that does not verify
 * is 403, and keys that cannot be fetched are 503. Never 200 - WHILE THIS
 * CODE RUNS. On the Workers Free plan, once the day's 100,000 Functions
 * requests are spent, a project left on "Fail open" serves its static files
 * with no Function at all, so no gate and no /admin door, until midnight
 * UTC - and refused requests count toward that allowance, so anyone can
 * spend it. The project must be set to Fail closed (DEPLOY.md §3); that is
 * a dashboard setting no code here can check.
 *
 * Two paths stay open, the same two the /admin door leaves open and for the
 * same reasons: /admin/api/login is how a person reaches Access in the first
 * place, and /admin/api/whoami answers {signed_in: false} and holds nothing.
 * The /admin door still stands behind this one for everything else under
 * /admin, so those paths are checked twice; that is the price of each door
 * being whole on its own.
 *
 * A refused page gets a short holding page with a sign-in link rather than a
 * bare error, because the person most likely to see it is somebody who was
 * sent a link. It names nothing about the board. A refused endpoint or a
 * non-GET gets JSON. Every refusal is noindex and no-store.
 *
 * LAUNCH IS ONE LINE, AND IT IS BOARDS_OPEN, NOT GATED (owner, 2026-12-11,
 * option C: "Open the job and company pages, keep the landing page as the
 * front door"). Set BOARDS_OPEN to true and push (DEPLOY.md §5). GATED stays
 * true: false is option B, the whole site with no gate at all. Access stays
 * on /admin either way. selftest drives the gate with the switch both ways,
 * whichever is committed, so the flip needs no test edit.
 *
 * TWO SIGN-INS OPEN THE BOARDS SINCE 2026-11-13: ours, and Access. Every
 * Access sign-in takes a Zero Trust seat and the free plan has 50, after
 * which Cloudflare turns the next person away, so members sign in with the
 * site's own sign-in (functions/_session.js: email or Google, a cookie the
 * site signs, nothing stored) and Access keeps /admin for the owner and the
 * admins he lists. An Access sign-in still opens the boards, so the owner
 * needs one sign-in, not two. Ours never opens /admin: that door reads
 * Access alone (functions/admin/_middleware.js).
 */
import { verify, tokenOf } from "./_access.js";
import { SITE, NAME } from "./_brand.js";
import { sessionOf, ours as ourCookie, onSite, unseal, SESSION, PENDING } from "./_session.js";
import { CARD_CSS, FORM_CSS, emailForm, themeOf, themeSwitch } from "./_card.js";
import { siteKey, widget } from "./_turnstile.js";

export const GATED = true;

/* LAUNCH, OPTION C: THE BOARDS OPEN TO READ, ONE SWITCH (owner, 2026-12-11:
 * "Open the job and company pages, keep the landing page as the front
 * door"). False, today: the boards are for signed-in members, as since
 * 2026-10-22. True: a visitor with no sign-in may READ the boards - the app
 * at / with any address but the bare front door (which stays the landing
 * page), the company, conference and state pages, and the files those draw
 * (BOARD, below). Everything else keeps its sign-in: every endpoint under
 * /api/ (a new alert subscription, saved roles, /api/me, ratings, Job
 * Hunter's), /claim, /alerts without a subscriber's own link, /beta, and
 * /admin, which Access guards as well. Flip it once the legal pages are
 * live; flipping it back and pushing is the rollback (DEPLOY.md §5).
 * build_site reads it too (boards_signed_in): robots.txt, the sitemap and
 * the front page's links follow it in the same deploy. */
export const BOARDS_OPEN = false;

/* JOB HUNTER'S SIGN-IN (owner, 2026-11-23, design C) adds the last four:
 * Access trades a code at /oidc/token server to server and reads /oidc/jwks
 * and the discovery document, none of it with a sign-in of ours, and Access
 * sends a person to /oidc/authorize BEFORE they have one, which it then asks
 * for itself (functions/oidc/). Each checks what it needs on its own.
 *
 * THE CRAWLER'S TWO (Web Bot Auth, owner 2026-12-19): its page, /crawler,
 * which its User-Agent links, and its key directory, which Cloudflare and
 * any site read with no sign-in to check a signed request is ours
 * (scripts/bot_auth.py; signing PAUSED since 2026-12-23 until Cloudflare
 * verifies the key, bot_auth.CLOUDFLARE_VERIFIED - both stay open meanwhile).
 * Both public by nature; neither names the board. */
export const OPEN = new Set(["/admin/api/whoami", "/admin/api/login", "/api/whoami",
  "/signin", "/signin/email", "/signin/check", "/signin/code", "/signin/link", "/signin/out", "/signin/theme",
  "/signin/google", "/signin/google/callback",
  "/oidc/authorize", "/oidc/token", "/oidc/jwks", "/.well-known/openid-configuration",
  "/crawler", "/.well-known/http-message-signatures-directory"]);

/* "CONTINUE WITH GOOGLE" ON THE LANDING PAGE AND THE SIGN-IN PAGES (owner,
 * 2026-11-02: "Can I have the cloudflare sign in and future google sign in on
 * the landing page"). Since 2026-11-13 Google is the site's own sign-in
 * (functions/signin/google.js, Google's OAuth with our own client), not an
 * Access application. False until GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET
 * are Pages secrets and the owner's own run lands on the board (DEPLOY.md
 * §3a step 3); until then /signin/google sends a person to the email sign-in. The
 * pages carry both versions of every line that changes, between
 * <!--google-on--> and <!--google-off--> markers, and signinBlocks() keeps
 * the one this says. */
export const GOOGLE = false;

export function signinBlocks(html, google = GOOGLE) {
  const keep = google ? "on" : "off", drop = google ? "off" : "on";
  return String(html)
    .replace(new RegExp(`<!--google-${drop}-->[\\s\\S]*?<!--/google-${drop}-->`, "g"), "")
    .replace(new RegExp(`<!--/?google-${keep}-->`, "g"), "");
}
/* build_site.sign_in_version() applies the same rule to landing.html when it
 * ships it, so /landing (served as-is to a signed-in person) is one version
 * too; landingPage() still runs this, for a build older than the flag. */

/* Google's own mark, as its sign-in button guidelines draw it (light theme:
 * white fill, #747775 stroke, #1F1F1F label in Google Sans Medium). */
export const G_MARK = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 48 48" style="flex:none">'
  + '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>'
  + '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
  + '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>'
  + '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>'
  + '</svg>';

/* The landing page, served at / to a visitor with no verified sign-in.
 * Pages answers it at /landing (it redirects /landing.html there). */
export const LANDING = "/landing";

/* THE HOLIDAY SCENE'S LAST DAY (owner, 2026-12-31: his own picture "for the
 * home page or landing screen", then "drop the sign, take it down Jan 6").
 * From 00:00 New York time on this date (January is EST, UTC-5) the front
 * door is served without the scene, whatever build is live: the picture's
 * own build rule (build_site.scene_version, which reads this line) needs a
 * deploy of a board read that day, and the sanity gate can refuse that
 * deploy. Both cut the same <figure class="scene"> and the blank lines after
 * it, so the page is the same either way. /landing, which only a signed-in
 * person is sent to as the plain file, follows the build. */
export const SCENE_UNTIL = "2027-01-06";

export function sceneCut(html, now = Date.now()) {
  const [y, m, d] = SCENE_UNTIL.split("-").map(Number);
  if (now < Date.UTC(y, m - 1, d, 5)) return String(html);
  return String(html).replace(/<figure class="scene">[\s\S]*?<\/figure>\n*/g, "");
}

/* What the landing page loads, and nothing else: the mascot kit, its art (the
 * owner's own pictures, in assets/mascot/art/, 2026-12-31) and the front
 * page's share card. Matched on the RAW path with a closed character set, so
 * no encoded slash, dot segment or other spelling can reach a board file
 * through it. Company logos are the board's and stay gated. */
export const PUBLIC = [
  /^\/assets\/mascot\/(svg|png|favicon)\/[A-Za-z0-9@_-]+\.(svg|png)$/,
  /^\/assets\/mascot\/art\/[A-Za-z0-9@_-]+\.webp$/,
  /^\/assets\/og\/home\.png$/,
  /^\/robots\.txt$/,
  /^\/sitemap\.xml$/,
  // the sector names, which the alerts page draws its choices from: the
  // public taxonomy, not the board (company-names.json stays gated)
  /^\/data\/sectors\.json$/,
];

/* THE BOARDS, TO READ, once BOARDS_OPEN is true: what the board app, the
 * company, conference and state pages, and the feeds a reader subscribes to
 * are, and the files they draw. Matched like PUBLIC, on the RAW path with a
 * closed character set and no leading dot, so no encoded slash, dot segment
 * or other spelling reaches anything else through it; GET and HEAD only.
 * Not here, so still signed-in: /api/ (every endpoint), /alerts and /claim
 * (their token links pass on their own, above), /landing (served at /
 * only), /beta, /admin, the meta-*.json indexes the middleware reads
 * itself, the rest of data/ and the logos waiting for review in
 * assets/logos/review/. */
const SEG = "[A-Za-z0-9_-][A-Za-z0-9._-]*";
export const BOARD = [
  /^\/(index\.html)?$/,                       // the app (the bare / is the landing, answered first)
  new RegExp(`^/(c|e|s)/${SEG}$`),            // company, conference and state pages; a floor's .ics
  new RegExp(`^/cal/${SEG}\\.ics$`),          // the calendar feeds
  /^\/(conferences\.ics|feed\.xml)$/,
  /^\/data\/(board|company-names)\.json$/,
  new RegExp(`^/data/detail/${SEG}\\.json$`),
  new RegExp(`^/data/jd/${SEG}\\.json$`),      // a company's job ads, fetched when a role opens
  new RegExp(`^/assets/logos/${SEG}\\.(png|svg|jpe?g|webp|gif|ico)$`),
  /^\/assets\/og\/[a-z]+\.png$/,
];

export function isBoard(request) {
  const raw = new URL(request.url).pathname;
  return BOARD.some((rx) => rx.test(raw));
}

/* The front door: / with no query, or only the tracking parameters a
 * shared link picks up. /?tab=jobs, /?role=... and every other query is the
 * board, deep-linked, and needs a sign-in like any board page. */
export function isFrontDoor(url) {
  if (url.pathname !== "/") return false;
  for (const k of url.searchParams.keys()) {
    if (!/^(utm_[a-z]+|ref|gclid|dclid|fbclid|li_fat_id|msclkid|twclid|ttclid|igshid|mc_cid|mc_eid|_hsenc|_hsmi)$/i.test(k)) return false;
  }
  return true;
}

function isPublicFile(request) {
  const raw = new URL(request.url).pathname;
  return PUBLIC.some((rx) => rx.test(raw));
}

/* The landing page, from the site's own files. Never cached by anyone: the
 * same address answers the boards to a signed-in person, so a kept copy of
 * either would show the wrong one after a sign-in or a sign-out. No
 * noindex: this is the page meant to be found. */
async function landingPage(request, env) {
  let res = null;
  try {
    res = env && env.ASSETS ? await env.ASSETS.fetch(new URL(LANDING, request.url).toString()) : null;
  } catch { res = null; }
  if (!res || res.status !== 200) return null;
  const body = request.method === "HEAD" ? null : sceneCut(signinBlocks(await res.text()));
  return new Response(body, { status: 200, headers: {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store", "vary": "Cookie" } });
}

const HEADERS = { "cache-control": "no-store", "x-robots-tag": "noindex" };

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* The sign-in card's look, light and dark, and its email form: functions/_card.js,
 * shared with the sign-in pages. Re-exported for the modules that read it here. */
export { CARD_CSS };

export function holdingPage(url, status, line, heading = "Sign in to see this page.", google = GOOGLE,
                            theme = "dark", pending = false, turnstile = "") {
  // Back to the page they asked for once they are signed in. The sign-in
  // only follows a same-site path (_to.js), so this cannot become an open
  // redirect. Our own sign-in since 2026-11-13; /admin/api/login is the
  // admin's, through Access.
  const here = url.pathname + url.search;
  const back = `${SITE}/signin?to=${encodeURIComponent(here)}`;
  const viaGoogle = `${SITE}/signin/google?to=${encodeURIComponent(here)}`;
  // THE ADDRESS BOX ON THE CARD ITSELF (owner, 2026-11-14: "do it please!"),
  // so a person who opened a shared role signs in from this card, not from a
  // second page. Only on the site's own address (or a local preview): the
  // form posts to this host, and a sign-in made anywhere else would set a
  // cookie the site does not read. Elsewhere (www, the old domain, the
  // pages.dev alias) the card links to the sign-in on the site, as before.
  const inline = !onSite(url);
  // A SIGN-IN ALREADY ASKED FOR on this device: its code box first (review,
  // 2026-11-14). Without it a person back on a shared link, code in hand,
  // could only ask again, which spent an allowance and made that code stop
  // matching; /signin already sends such a person to /signin/check.
  const codeFirst = inline && pending
    ? `<a class="btn" href="/signin/check">Type the code from your email</a>
<p class="or">or send a new email</p>
` : "";
  // THE BOT CHECK'S WIDGET in the box once both of its values are set
  // (functions/_turnstile.js: `turnstile` is its site key, "" while it is off)
  const box = inline ? codeFirst + emailForm(here, "", widget(turnstile, theme)) : "";
  // THE SIGN-IN PAGE IS OPTION 1 of the landing canvas (owner, 2026-10-22: "I do
  // love 1 sign in"). It names nothing about the page asked for - that page is
  // not public - and carries no script, so the holding policy (no script at
  // all) holds. Its one image is the mascot kit's, which the gate serves to
  // anyone (PUBLIC).
  const html = `<!doctype html>
<html lang="en" data-theme="${theme === "light" ? "light" : "dark"}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Sign in to see this page &middot; ${esc(NAME)}</title>
<link rel="icon" href="/assets/mascot/svg/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;600;800&amp;display=swap">
<!--google-on--><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Google+Sans:wght@500&amp;display=swap"><!--/google-on-->
<style>
${CARD_CSS}${FORM_CSS}</style></head>
<body><main><div class="card">
<img src="/assets/mascot/svg/head-offer-in.svg" width="96" height="96" alt="">
<p class="kick">${esc(NAME)}</p>
<h1>${esc(heading)}</h1>
<p>${esc(line)}</p>
<p class="next">Once you are in, subscribe to job alerts and the roles that fit come to you.</p>
<div class="acts">
<!--google-on--><a class="btn btn-g" href="${esc(viaGoogle)}">${G_MARK}Continue with Google</a>
${inline ? `<p class="or">or with your email</p>
${box}` : `<a class="btn" href="${esc(back)}">Sign in with email</a>`}<!--/google-on-->
<!--google-off-->${inline ? box : `<a class="btn" href="${esc(back)}">Sign in</a>`}<!--/google-off-->
<a class="about" href="${esc(SITE)}/">What is ${esc(NAME)}?</a>
</div>
${themeSwitch(theme, here)}
</div></main></body></html>
`;
  return new Response(signinBlocks(html, google), {
    status, headers: { ...HEADERS, "content-type": "text/html; charset=utf-8" } });
}

async function refuse(request, env, url, status, error, line, heading) {
  const page = (request.method === "GET" || request.method === "HEAD")
    && !url.pathname.startsWith("/api/") && !url.pathname.startsWith("/admin/api/");
  if (page) {
    let pending = false;
    try { pending = !!(await unseal(env, "pending", ourCookie(request, PENDING))); } catch { pending = false; }
    return holdingPage(url, status, line, heading, GOOGLE, themeOf(request), pending, siteKey(env));
  }
  return new Response(JSON.stringify({ error }), {
    status, headers: { ...HEADERS, "content-type": "application/json" } });
}

/* null means "let it through"; anything else is the response to send. */
/* A MAIL CLIENT'S ONE-CLICK UNSUBSCRIBE (RFC 8058) passes the gate. Digests
 * go out while the site is private, they carry List-Unsubscribe, and the
 * mail provider's POST carries no cookie and no sign-in by design - so the
 * gate turned every Unsubscribe button into a silent 403 (third review,
 * 2026-10-07). Only that exact shape passes: a POST to /api/alerts with a
 * well-formed ?t= and a form body. alerts.js then requires the body to say
 * List-Unsubscribe=One-Click and answers the same whatever the token, so it
 * opens nothing and tells nothing. A JSON POST, a GET, or no token is gated. */
function isOneClickUnsubscribe(request, url) {
  if (request.method !== "POST" || url.pathname !== "/api/alerts") return false;
  if (!/^[A-Za-z0-9_-]{40,64}$/.test(url.searchParams.get("t") || "")) return false;
  const ctype = (request.headers.get("content-type") || "").toLowerCase();
  return ctype.includes("application/x-www-form-urlencoded")
      || ctype.includes("multipart/form-data");
}

/* A SUBSCRIBER'S OWN LINK PASSES (review, 2026-10-22). Every alert email
 * carries the subscription's token in its "Change what you get" and "Stop
 * these emails" links (scripts/digest.py) and in the confirmation email
 * (functions/api/alerts.js): the token IS the subscriber's identity, and
 * alerts.js answers the same for any token it does not hold. Gated, a
 * subscriber on a phone that is not signed in had to sign in to stop the
 * emails, which the law on commercial email does not allow and the landing
 * page promised against. So these pass, and only with a well-formed token:
 *   GET/HEAD /alerts?t=<token>        the settings page itself, no data
 *   GET /api/alerts?t=<token>         that subscription's settings
 *   POST /api/alerts, JSON, action confirm/update/sync/stop with a
 *        well-formed body.token      read off a CLONE, so alerts.js still
 *                                     reads the body it was sent
 * A NEW subscription (action "subscribe", no token) still needs a sign-in:
 * the owner wants people to log in and subscribe. */
const TOKEN = /^[A-Za-z0-9_-]{40,64}$/;
const TOKEN_ACTIONS = new Set(["confirm", "update", "sync", "stop"]);

async function isSubscriberLink(request, url) {
  const p = url.pathname;
  const reading = request.method === "GET" || request.method === "HEAD";
  if (reading && /^\/alerts(\.html)?\/?$/.test(p)) return TOKEN.test(url.searchParams.get("t") || "");
  if (p !== "/api/alerts") return false;
  if (request.method === "GET") return TOKEN.test(url.searchParams.get("t") || "");
  if (request.method !== "POST") return false;
  const ctype = (request.headers.get("content-type") || "").toLowerCase();
  if (!ctype.includes("application/json")) return false;
  let body = null;
  try { body = await request.clone().json(); } catch { return false; }
  return !!body && typeof body === "object" && !Array.isArray(body)
    && TOKEN_ACTIONS.has(body.action) && typeof body.token === "string" && TOKEN.test(body.token);
}

/* With the boards open the card is met only at the doors that still need a
 * sign-in, so it names those instead of the boards. */
const SIGN_IN_LINE = (BOARDS_OPEN
  ? "Job alerts, saved roles and company claims are for signed-in members. "
  : "The job, company and conference boards are for signed-in members. ")
  + (GOOGLE ? "Signing in is free: Google, or your email and a one-time code. No password."
            : "Signing in is free: your email and a one-time code, no password.");

/* Pages answers /signin/ (a trailing slash) with the same handler as
 * /signin, so the sign-in paths pass with one; nothing else does (a
 * trailing slash on /admin/api/login is still not the open path). */
const isOpen = (p) => OPEN.has(p) || (/^\/signin(\/[a-z]+)*\/$/.test(p) && OPEN.has(p.slice(0, -1)));

export async function gate(request, env) {
  if (!GATED) return null;
  const url = new URL(request.url);
  if (isOpen(url.pathname)) return null;
  if (isOneClickUnsubscribe(request, url)) return null;
  if (await isSubscriberLink(request, url)) return null;
  // OUR OWN SIGN-IN first: an HMAC over a cookie, no network, no seat
  if (await sessionOf(request, env)) return null;
  const ours = !!ourCookie(request, SESSION);
  const token = tokenOf(request);
  let claims = null, unverifiable = false;
  if (token) {
    try { claims = await verify(token, env); }
    catch { unverifiable = true; }
  }
  if (claims) return null;
  // NOT SIGNED IN (or a sign-in that cannot be checked): the front door and
  // its own files, and nothing else
  const reading = request.method === "GET" || request.method === "HEAD";
  if (reading && isFrontDoor(url)) {
    const page = await landingPage(request, env);
    if (page) return page;
  }
  if (reading && isPublicFile(request)) return null;
  // LAUNCH, OPTION C: the boards to anyone, signed in or not, and so to a
  // sign-in that cannot be checked just now too (a public page does not
  // wait on Access's keys); the bare / was answered above
  if (BOARDS_OPEN && reading && isBoard(request)) return null;
  if (unverifiable) {
    return refuse(request, env, url, 503, "sign_in_unverifiable",
      "Your sign-in could not be checked just now. Try again in a minute.",
      "We could not check your sign-in.");
  }
  return refuse(request, env, url, 403, "not_signed_in",
    token || ours ? "Your sign-in has expired or is not for this site. Sign in again." : SIGN_IN_LINE);
}
