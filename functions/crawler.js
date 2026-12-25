/* THE CRAWLER'S OWN PAGE, https://sledjobs.com/crawler (owner, 2026-12-19:
 * "set up the Cloudflare verified bot for Gusto"). Cloudflare's verified-bot
 * form asks where a site owner can read what a bot is; the crawler's
 * User-Agent links here (scripts/ats.py UA). Public: OPEN in
 * functions/_gate.js. A plain page drawn in the sign-in card's style
 * (functions/_card.js), no script, served under the "none" policy
 * (scripts/csp.py). It names no person and no mail address: questions go to
 * the public repository's issues.
 *
 * UA below must be scripts/ats.py's UA exactly, and BROWSER_UA
 * scripts/render_fetch.py's (selftest checks both).
 *
 * EVERY CLAIM HERE IS ONE THE CODE KEEPS (owner, 2026-12-25: "comply with
 * cloudflare", answering Cloudflare's BotBase review, which found the page
 * said more than the crawler did: the JSON feeds and POST searches never
 * asked robots.txt, and Workday boards GitHub was refused were read again
 * from the owner's Mac). Since then robots.txt is asked before every request
 * and at every redirect hop, feeds and APIs included (ats._asked, ats.follow,
 * render_fetch.route_rule); a robots.txt Disallow keeps out that address, not
 * the host. A refusal - a 401 or 403, a 429 that comes again once its
 * Retry-After was honoured, a Retry-After longer than ats.HOLD_MAX (300 s,
 * "five minutes" below), robots.txt itself answering 401/403/429, a
 * challenge (robots.challenge) - is noted for the host (ats.note_refused,
 * keyed by ats.refusal_key: www/apex and http are one site) in the file
 * GOVTECH_DOCK_REFUSED_HOSTS names, which the steps of one nightly run share
 * (refresh.yml), and nothing is sent there again until ats.REFUSED_FOR (20
 * hours) has passed (ats.refused_host): no other machine, network, browser,
 * endpoint or address form is tried. The headless browser renders only a page
 * that answered normally, asks robots.txt for each request it makes, drops
 * every request to a refused host (render_fetch.may_ask), refuses the host
 * for the run on a 401/403 to the page or its data requests or on a
 * challenge, and stops a page's requests to a host that answers it 429 (it
 * cannot honour Retry-After). Every browser reader sends render_fetch.UA.
 * Change the code and this page together
 * (check_the_crawler_page_says_what_the_crawler_does pins the words and the
 * numbers, check_the_crawler_asks_robots_before_every_request,
 * check_a_refused_host_is_asked_nothing_more_this_run,
 * check_a_refusal_is_shared_by_every_step_of_the_run,
 * check_a_long_retry_after_is_never_asked_early and
 * check_a_refusal_is_held_for_the_hours_the_crawler_page_says the
 * behaviour). The "Who runs it" paragraph waits on the owner's own facts: add
 * nothing to it that he has not given.
 *
 * SIGNING IS PAUSED (owner, 2026-12-23: "Pause signing until verified"): while
 * scripts/bot_auth.py's CLOUDFLARE_VERIFIED is "", nothing is signed and this
 * page must say so (bar the single test GET `bot_auth.py --try` sends on
 * purpose); when the owner turns it on, re-word "How to recognise it", the
 * browser paragraph's "not signed yet either" included, and this comment
 * (check_the_crawler_page_says_which_requests_are_signed pins both).
 */
import { NAME, SITE, DOMAIN } from "./_brand.js";
import { THEME_CSS, esc, themeOf } from "./_card.js";

export const UA = `Mozilla/5.0 (compatible; govtech-dock/1.0; +${SITE}/crawler)`;
export const BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 " +
  `(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 (compatible; govtech-dock/1.0; +${SITE}/crawler)`;
export const TOKEN = "govtech-dock";
export const DIRECTORY = "/.well-known/http-message-signatures-directory";
export const ISSUES = "https://github.com/westjw/govtech-dock/issues";

const CSS = `${THEME_CSS}
  *,*::before,*::after{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
    font:17px/1.6 Archivo,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
  main{max-width:760px;margin:0 auto;padding:72px 32px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:40px 44px}
  .head{display:flex;align-items:center;gap:16px}
  .head img{display:block;width:64px;height:64px;padding:4px;border-radius:50%;background:var(--tile)}
  .kick{margin:0;font-size:13px;line-height:18px;font-weight:600;letter-spacing:.1em;text-transform:uppercase;color:var(--dim)}
  h1{margin:4px 0 0;font-size:32px;line-height:38px;font-weight:800;letter-spacing:-.02em}
  h2{margin:32px 0 0;font-size:19px;line-height:26px;font-weight:800}
  p,ul{margin:12px 0 0}
  ul{padding-left:22px}
  li{margin:4px 0}
  a{color:var(--link)}
  a:hover{color:var(--ink)}
  a:focus-visible{outline:3px solid var(--link);outline-offset:3px}
  code,pre{font:15px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
  pre{margin:12px 0 0;padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:var(--bg);
    white-space:pre-wrap;word-break:break-all}
  .foot{margin-top:32px;padding-top:16px;border-top:1px solid var(--line);font-size:15px;color:var(--dim)}
  @media (max-width:720px){main{padding:32px 16px}.card{padding:28px 22px}h1{font-size:28px;line-height:34px}}
`;

export function page(theme = "dark") {
  const t = theme === "light" ? "light" : "dark";
  return `<!doctype html>
<html lang="en" data-theme="${t}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Our crawler &middot; ${esc(NAME)}</title>
<meta name="description" content="What the ${esc(NAME)} crawler (${TOKEN}) is, what it reads, how it identifies itself and how to opt out.">
<link rel="icon" href="/assets/mascot/svg/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;600;800&amp;display=swap">
<style>
${CSS}
</style></head>
<body><main><div class="card">
<div class="head"><img src="/assets/mascot/svg/head-offer-in.svg" width="64" height="64" alt="">
<div><p class="kick">${esc(NAME)}</p><h1>Our crawler</h1></div></div>

<h2>Who runs it</h2>
<p>${esc(NAME)} (<a href="/">${esc(DOMAIN)}</a>) is a job board for the companies that sell to state and local
government and education. Its crawler, <code>${TOKEN}</code>, collects the roles those companies post
so people can find them in one place.</p>

<h2>What it reads</h2>
<ul>
<li>Public job boards and careers pages, and the public JSON feeds and APIs that job-board
platforms publish for them</li>
<li>Company newsrooms and press pages</li>
<li>Conference and trade-show sites</li>
<li>Company websites, to learn what a company does</li>
</ul>
<p>Only what is public. It never signs in, never fills in forms and never reads anything behind a login.</p>

<h2>How it behaves</h2>
<ul>
<li>Before every request it asks the site's <code>robots.txt</code> whether that address may be read,
and obeys the answer. That holds for job-board APIs and JSON feeds as much as for pages, for a
search sent by POST, and at every redirect: each new address is asked before it is requested. An
address <code>robots.txt</code> closes is never requested.</li>
<li>It paces its requests to each host. When a site answers HTTP 429 it sends that site nothing more
until the wait the site's <code>Retry-After</code> asks has passed, and then may ask once more, from
the same machine. A <code>Retry-After</code> longer than five minutes is not waited out: the crawler leaves
that site alone for the rest of the run instead.</li>
<li>When a site refuses it (it answers 401 or 403, it still answers 429 after that wait, its
<code>robots.txt</code> itself answers 401, 403 or 429, or it shows a challenge or CAPTCHA) the crawler
leaves that site alone for the rest of the run. The refusal goes on a list shared by every step of
that night's run, and no step sends the site anything more: no page, feed, API, POST or
<code>robots.txt</code>, at any form of its address (with or without <code>www</code>, by http or
https). A refusal is held for 20 hours; the next night's run asks once more, in the same way. It
never solves a challenge and never tries another way in: not from another machine or network, not
in a browser, not at another form of the site's address. Jobs from a site that refused
show on the board as not read, never as no jobs.</li>
<li>Some pages answer normally but only show their jobs once their JavaScript runs. Only such a
page is opened in a headless browser, never one that refused. The browser asks
<code>robots.txt</code> for every request it makes, the page's scripts, data requests and frames
included, and drops each one <code>robots.txt</code> closes and each one to a site that has refused
the crawler. A 401 or 403 to the page or its data requests, or a challenge, is a refusal like any
other; a 429 stops that page's requests to that site.</li>
</ul>

<h2>How to recognise it</h2>
<p>Its User-Agent is exactly:</p>
<pre>${esc(UA)}</pre>
<p>In the headless browser, every one of its readers identifies as Chrome with the same name and
link added, exactly:</p>
<pre>${esc(BROWSER_UA)}</pre>
<p>Signing with <a href="https://datatracker.ietf.org/doc/draft-meunier-web-bot-auth-architecture/">Web Bot Auth</a>
(HTTP Message Signatures, RFC 9421) is set up: the Ed25519 key's public half is published in our
<a href="${DIRECTORY}">key directory</a>, and a signed request carries <code>Signature-Agent: "${esc(SITE)}"</code>,
<code>Signature-Input</code> and <code>Signature</code> headers. But requests are not signed until
Cloudflare has verified the key, apart from an occasional single test request we send on purpose to
check it. Until then an unsigned request with this User-Agent is ours.</p>
<p>The headless browser's requests carry the <code>${TOKEN}</code> name too and are not signed yet
either, so an unsigned request with that User-Agent can still be ours.</p>

<h2>How to opt out</h2>
<p>Add this to your site's <code>robots.txt</code> and the crawler will stop reading it:</p>
<pre>User-agent: ${TOKEN}
Disallow: /</pre>

<h2>Questions</h2>
<p>Open an issue on the project's public repository:
<a href="${ISSUES}">github.com/westjw/govtech-dock/issues</a>.</p>

<p class="foot">${esc(NAME)} &middot; <a href="/">${esc(DOMAIN)}</a></p>
</div></main></body></html>
`;
}

export async function onRequestGet({ request }) {
  const html = page(themeOf(request));
  return new Response(request.method === "HEAD" ? null : html, { status: 200, headers: {
    "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=3600" } });
}

export const onRequestHead = onRequestGet;
