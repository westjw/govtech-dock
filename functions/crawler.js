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
 * from the owner's Mac). Claim by claim, as the code keeps it:
 *   - robots.txt is asked before every request and at every redirect hop,
 *     feeds, APIs and POSTs included (ats._asked, ats.follow); a Disallow
 *     closes that address, never the host;
 *   - requests to one host start at least ats.HOST_PAUSE (0.5 s, "half a
 *     second") apart, keyed like a refusal (ats._gate_key is
 *     ats.refusal_key; Workday's tenants share one gate);
 *   - a 429 holds that host's gate for its Retry-After (ats.RATE_LIMIT_PAUSE
 *     where it names none), written into the job's file so the job's later
 *     steps wait it out too (ats._hold, "holds"); when the hold ends exactly
 *     one request goes out at that gate and every other waits for its answer
 *     (ats._probe_claim, _probe_wait, heard); a 429 to it, or a Retry-After
 *     longer than ats.HOLD_MAX (300 s, "five minutes"), is a refusal. The
 *     hold is the job's: it is not in the ledger below, and it is said of the
 *     crawler's plain requests (the browser drops, while a hold runs, what it
 *     would send that host - render_fetch.may_ask, ats.hold_remaining - and
 *     takes no part in the one probe);
 *   - a refusal - a 401 or 403, that lasting 429, robots.txt itself
 *     answering 401/403/429 (robots.py), a challenge at any status
 *     (robots.challenge) - is noted for the host (ats.note_refused, keyed by
 *     ats.refusal_key: the host name, so www/apex, http and a port are one,
 *     another host name another) at once, in memory and in the file
 *     GOVTECH_DOCK_REFUSED_HOSTS names in the job's runner temp directory,
 *     which that job's steps share ("within a job at once"). Before the
 *     workflow's commit step (2026-12-25) refusals_ledger.py --merge folds
 *     that file's hosts and short reasons into the public ledger
 *     data/refusals/<workflow>.json, one file per workflow, staged by that
 *     commit; every process of the crawler reads the ledger at first use (and
 *     hourly after: ats._seed_refusals, refusal_records.ledger_refusals) and
 *     sends nothing to a host noted there within ats.REFUSED_FOR ("20
 *     hours"), on GitHub and off it. The page's qualifier is the code's: only
 *     a job that STARTS after its workflow committed sees it, and a job that
 *     commits nothing (a failed run whose commit step is skipped, the board
 *     sweep's machines and the page-read trial, whose ledgers leave as
 *     artifacts, an add-company pull request until it is merged) keeps its
 *     refusals for that job alone ("A job that saves nothing ...");
 *   - off GitHub (GITHUB_ACTIONS is not 'true': a person's hand-run) the same
 *     seeding takes in the board's last records too, whatever their age
 *     (refusal_records.board_refusals: board.json unreadable refusals,
 *     refusing hiring notes, link_health, the scrub's tries still resting,
 *     the Blocked boards queue, blocked sources), and the desk refuses the
 *     same records (admin.desk_refusal). Nothing is sent to a noted or seeded
 *     host (ats.refused_host, at the gate, robots.txt included);
 *   - no other machine, network, browser, endpoint, address form or hand-run
 *     is used to get round a refusal: workday_snapshot.py always refuses to
 *     run (PAUSED, on GitHub or off it); bot_auth --try and blocked_sources
 *     --check run on GitHub Actions only (and --try reads its answer as every
 *     crawler answer is read, ats._answer_refuses); discover_js runs on
 *     GitHub only unless a person passes --local-ok, and then seeds as above;
 *   - the headless browser opens only a page that answered normally and was
 *     not refused (render_fetch.refusal, refused_earlier), asks robots.txt
 *     for each request and each redirect hop it makes (route_rule,
 *     pass_through), drops every request to a refused host or one under a
 *     429 hold (may_ask), runs no service worker, opens no WebSocket and
 *     loads no other window (service_workers="block", no_sockets,
 *     only_this_page); a 401/403 to any request but an image, media or font
 *     (render_fetch.PASSIVE_KINDS), or a challenge (a Cloudflare one on any
 *     request at all), refuses the host for the job and so for the ledger
 *     (note_refusal -> note_run_refusal -> ats.note_refused); a 429 stops the
 *     page's requests to that host and holds the host at ats's gate
 *     (hold_browser_429 -> ats.hold_429);
 *   - every browser reader sends render_fetch.UA.
 * Change the code and this page together
 * (check_the_crawler_page_says_what_the_crawler_does pins the words and the
 * numbers; check_the_crawler_asks_robots_before_every_request,
 * check_a_refused_host_is_asked_nothing_more_this_run,
 * check_a_refusal_is_shared_by_every_step_of_the_run,
 * check_a_429_hold_is_honoured_by_the_jobs_later_steps,
 * check_a_long_retry_after_is_never_asked_early,
 * check_one_request_goes_out_when_a_429_hold_ends,
 * check_a_refusal_in_the_ledger_is_honoured_for_twenty_hours_by_every_job,
 * check_off_github_the_boards_records_refuse_a_host,
 * check_every_crawling_workflow_keeps_its_refusals_in_the_ledger,
 * check_a_refusals_ledger_holds_hosts_and_short_reasons_only,
 * check_every_redirect_hop_a_browser_takes_is_asked_first,
 * check_a_browser_refused_on_a_script_leaves_the_host_and_waits_out_a_hold,
 * check_every_crawling_browser_blocks_service_workers_sockets_and_other_windows
 * and check_a_refusal_is_the_jobs_and_is_not_kept_for_good the behaviour).
 * The "Who runs it" paragraph waits on the owner's own facts: add nothing
 * to it that he has not given.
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
address <code>robots.txt</code> closes is never requested. A <code>Disallow</code> closes only the
addresses it names; it is not a refusal of the whole site.</li>
<li>It paces its requests to each site: its plain requests (all but the headless browser's, below)
to one site start at least half a second apart, longer for a few sites that have asked for it.</li>
<li>When a site answers HTTP 429, the crawler's plain requests to it wait until the wait the site's
<code>Retry-After</code> asks has passed, and then exactly one request asks once more, from the same
machine; no other request goes to that site until its answer is known. The wait holds for the whole
job: a later step of the same job waits it out too. A site that still answers 429 to that one request
has refused the crawler. A <code>Retry-After</code> longer than five minutes is not waited out: that
too is a refusal.</li>
<li>When a site refuses it (it answers 401 or 403, it still answers 429 after that wait, it asks for
a wait longer than five minutes, its <code>robots.txt</code> itself answers 401, 403 or 429, or it
shows a challenge or CAPTCHA at any status) the crawler leaves that site alone:
<ul>
<li>Within the job that met the refusal, at once: every step of that GitHub Actions job shares one
list of refused sites, and no step sends the site anything more: no page, feed, API, POST or
<code>robots.txt</code>.</li>
<li>Across jobs, for 20 hours: when that job's workflow saves its work, it saves the refused sites
with it, by host name, reason and time only, in a public ledger in the project's repository
(<code>data/refusals/</code>, one file per workflow). Every job of every workflow of the crawler that
starts after that reads the ledger before its first request and sends nothing to a site refused there
in the last 20 hours. A job that saves nothing (a run that failed before saving, or one that only
hands its findings to a person) keeps its refusals for that job alone.</li>
<li>Run by hand, off GitHub, the crawler reads the same ledger, and also leaves alone every site the
board's last records show refusing it, however long ago.</li>
</ul>
Once those 20 hours have passed (or once the job has ended, where it saved nothing), a scheduled job,
from the same GitHub network, may ask the site again, in the same way. It never solves a challenge and never tries another way in: not from another machine or
network, not in a browser, not through another endpoint or another form of the site's address, and not
by a person running it by hand or opening the site in their own browser. Jobs from a site that refused
show on the board as not read, never as no jobs.</li>
<li>A site, to the crawler, is a host name. <code>www.example.com</code> and
<code>example.com</code> are one site, by http or https and at any port; a different host name,
such as <code>jobs.example.com</code>, is a different site.</li>
<li>Some pages answer normally but only show their jobs once their JavaScript runs. Only such a
page is opened in a headless browser, never one that refused. The browser asks
<code>robots.txt</code> for every request it makes, the page's scripts, data requests and frames
included, and again at every redirect hop of each, and drops each one <code>robots.txt</code> closes,
each one to a site that has refused the crawler, and each one to a site whose 429 wait has not passed.
It runs no service worker, opens no WebSocket and loads nothing in a window the page opens. A 401 or
403 to any request it makes, other than for an image, a sound or video, or a font, is a refusal like
any other, and so is a challenge (a Cloudflare challenge on any request at all); a 429 stops that
page's requests to that site, which the crawler's plain requests then wait out as above.</li>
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
