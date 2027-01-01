/* THE CRAWLER'S OWN PAGE, https://sledjobs.com/crawler (owner, 2026-12-19:
 * "set up the Cloudflare verified bot for Gusto"). Cloudflare's verified-bot
 * form asks where a site owner can read what a bot is; the crawler's
 * User-Agent links here (scripts/ats.py UA). Public: OPEN in
 * functions/_gate.js. A plain page drawn in the sign-in card's style
 * (functions/_card.js), no script, served under the "none" policy
 * (scripts/csp.py). It names its operator and one mail address, and both
 * are the owner's own (2026-12-30: "have it be my name, john west", with the
 * address contact@sledjobs.com, which Cloudflare Email Routing forwards to
 * him): Cloudflare's BotBase review asked the page to say who runs the
 * crawler and how to reach them. No other person and no other address goes
 * here. Questions can also go to the public repository's issues. The address
 * sits inside <!--email_off--> so Cloudflare's email obfuscation leaves it as
 * written: its decoder is a script, which this page's policy would block.
 *
 * UA below must be scripts/ats.py's UA exactly, and BROWSER_UA
 * scripts/render_fetch.py's (selftest checks both).
 *
 * EVERY CLAIM HERE IS ONE THE CODE KEEPS, AND NONE IS WIDER THAN THE CODE
 * (owner, 2026-12-25: "comply with cloudflare", answering Cloudflare's BotBase
 * review, which found the page said more than the crawler did: the JSON feeds
 * and POST searches never asked robots.txt, and Workday boards GitHub was
 * refused were read again from the owner's Mac). Where the code holds back
 * more than a sentence says, that is fine; where a sentence would promise more
 * than the code guarantees, the sentence is narrowed and the limit said
 * plainly (2026-12-25, "comply with cloudflare": the page had promised the
 * browser asked robots.txt for every request, one probe with no other request
 * before its answer, the same ledger for a hand run, and a robots.txt 401 as
 * a refusal, and none of the four was true of the code). Claim by claim, as
 * the code keeps it:
 *   - robots.txt is checked before each request and at every redirect hop,
 *     feeds, APIs and POSTs included (ats._asked, ats.follow), against a copy
 *     a process read at most robots.TTL_RULES ("a day") before; a Disallow
 *     closes that address, never the host. The headless browser is no
 *     exception: it can reach no site by itself (render_fetch.launch_args,
 *     below);
 *   - robots.txt itself is read as robots._rules reads it (RFC 9309, and the
 *     owner's Ashby ruling of 2026-12-25, "yes keep ashby"): 200 its rules;
 *     401, 404, 410 or any other 4xx but 403 and 429 no rules; a 403, or a
 *     challenge at any status, the site refusing (noted under the host that
 *     answered); a first 429 held at the gate and asked again once its hold
 *     ends, a 429 again or a Retry-After past ats.HOLD_MAX refusing; a 5xx,
 *     any other answer, or none keeps the host out (TTL_SERVER, the hour; no
 *     answer is not kept, so the next request asks again); robots.txt's own
 *     redirects followed hop by hop, at most robots.MAX_REDIRECTS ("ten"),
 *     each hop's address first given to ats.plain_address (robots._ask: one
 *     it refuses - a backslash or '@' in its host part, a control character,
 *     a path that climbs - is no answer, which keeps the host asked out, and
 *     nothing is sent to it), then each at its own gate, which sends nothing
 *     to a refused host;
 *   - a site is ats.refusal_key's host name (www/apex, http and a port one,
 *     and a name in another script and its xn-- form one: idna.encode(host,
 *     uts46=True));
 *   - plain requests at one gate start at least ats.HOST_PAUSE (0.5 s, "half
 *     a second") apart within one process (_HOST_LAST is the process's: "each
 *     crawling program"), longer where a site asked (_GATE_PAUSES:
 *     app.jobvite.com), every Workday tenant at one gate (_SHARED_GATES); two
 *     jobs at once keep their paces apart;
 *   - a 429 holds the gate for its Retry-After (ats.RATE_LIMIT_PAUSE, "15
 *     seconds", where it names none; no workflow sets GOVTECH_DOCK_429_PAUSE),
 *     at most ats.HOLD_MAX (300 s, "five minutes"), written into the job's
 *     file so its later steps wait it out too (ats._hold, "holds"); when it
 *     ends one request goes out at the gate and the rest wait for its answer,
 *     at most ats.PROBE_WAIT (30 s, "half a minute"), after which the next
 *     goes, alone (_probe_claim, _probe_wait, heard); a 429 once the hold has
 *     ended, or a Retry-After past HOLD_MAX, refuses the host. A hold is not
 *     in the ledger: another job does not know it. The browser sends nothing
 *     to a held host, nor while its one probe is pending (render_fetch.
 *     may_ask: ats.hold_remaining, ats.probe_pending);
 *   - a refusal - a 401 or 403, a challenge at any status (robots.challenge,
 *     read off every plain answer's first ats.CHALLENGE_SNIFF bytes, 64 KB,
 *     streamed answers included: ats._answer_refuses), the 429s above,
 *     robots.txt's 403, challenge or 429 again - is noted for
 *     the host (ats.note_refused) at once, in memory and in the file
 *     GOVTECH_DOCK_REFUSED_HOSTS names in the job's runner temp directory,
 *     which the job's steps share. refusals_ledger.py --merge folds that
 *     file, before the commit step, into data/refusals/<workflow>.json (host,
 *     a fixed phrase, the time); each crawling job takes main's data/refusals/
 *     before its first request (selftest's _TAKE_MAIN_LEDGER, which keeps the
 *     checkout's copy where the fetch fails; conference-scrub and role-review
 *     check out main) and ats._seed_refusals honours on GitHub every entry
 *     within ats.REFUSED_FOR ("20 hours"). The page says what reaches main
 *     late or never: the board sweep's and the page-read trial's ledgers
 *     (artifacts) only when a person adds them, an add-company pull
 *     request's once merged, and a job that commits nothing (some rescue
 *     steps keep theirs) or whose merge fails (only a warning). A board
 *     sweep's machines run one at a time (max-parallel: 1), each folding in
 *     the earlier machines' refusals before it reads (--seed-job), and one
 *     that cannot reads nothing;
 *   - off GitHub (GITHUB_ACTIONS is not 'true': a hand run) ats seeds every
 *     ledger entry within refusals_ledger.KEEP_DAYS ("14 days"), origin/main's
 *     beside the working tree's (no fetch is made), and the board's records
 *     whatever their age (refusal_records.board_refusals), failing closed
 *     (RefusalsUnread); ats.mac_refused refuses Workday's job-board hosts
 *     (*.myworkdayjobs.com, *.myworkdaysite.com) while
 *     workday_snapshot.PAUSED holds, and ats.rippling.com and jobs.gusto.com.
 *     A hand run's own refusals reach no ledger;
 *   - no other door: workday_snapshot.py refuses to run (PAUSED); bot_auth
 *     --try and blocked_sources --check run on GitHub Actions only; discover_js
 *     runs on GitHub only unless a person passes --local-ok, and then seeds as
 *     above; the desk's capture worklist and Scrub tab leave refused sites
 *     out (admin.act_worklist, admin.q_scrub), Blocked boards shows their
 *     websites unlinked (admin.html RENDER.blocked) and Blocked sources the
 *     pages it tried (RENDER.sources); the Ask box, Paste an ATS, Set board
 *     and Add board propose or wire no board from one (admin._ask_probe,
 *     act_verify_board, act_set_board, page_belt.act_board,
 *     admin.desk_refused_board), and Set board and Add board none for a
 *     company held (own=True; the Ask box asks the pasted address and the
 *     board it names, not the company: a board proposal is Set board's to
 *     write, but a website-save proposal - any link for a company with no
 *     website, or a same-site page that is no listing (ask.read) - is
 *     act_save_website's, whose board probe asks only the pasted address and
 *     the board it finds, own=False, so a held company can be given a clean
 *     board that way, as by an agent's board proposal); an address the desk
 *     asks of is read as a browser reads it
 *     (admin._desk_reading: its UTS 46 form, percent-escapes decoded), and
 *     one spelt so a browser could open another host than it names - the
 *     wrong slashes after http: or https:, a backslash, '@' or '[' in its
 *     host part, a dot from another script or a character UTS 46 ignores,
 *     escaped or not - is held (DESK_UNPLAIN_WHY); a capture from one, for
 *     a company held refused, or naming no page is
 *     refused, nothing written (admin.act_capture, desk_refused_capture; an
 *     approved submission and a company's own claim ask own=False: their
 *     link, Blocked boards and the company's refused board, not its
 *     website's refusal); a task note from one, or for a company held, is
 *     neither taken nor applied (admin.act_task_note, apply_task_notes.
 *     held_back, which asks a website, board, posts-at or founded note's
 *     value however it begins and holds a website or board value that is no
 *     http(s) address; a posts-at note is an address or one of the two place
 *     words, posts_at.from_note); a founding year entered for a company held,
 *     or with a source giving an address on one, is not kept
 *     (admin.act_set_founded, act_patch - the company asked as on file and
 *     as patched - page_belt.act_founded: own=True, and
 *     admin.desk_typed_addresses reads the typed source - the source itself
 *     where it reads as an address, and the addresses desk_source_addresses
 *     finds in it, the hosts its query names included; free words such as
 *     "G2" give none - which only the belt's Founded editor sends; the
 *     Founding year tab and the company view take none, so a year typed
 *     there is asked of the company's own addresses alone), nor is an
 *     agent's founding year or location accepted at the desk for a company
 *     held or quoted from one (proposal_rulings._accept_fact, through
 *     admin.act_proposal_ruling: the quote's url asked as the Founded
 *     editor's source is, one hold, admin.desk_source_refusal, and held as
 *     not written plainly where it reads as no address; at both,
 *     DESK_UNPLAIN_WHY where a host it names will not encode), and the
 *     Founding year tab
 *     lists no held company (admin.founded_split, QUEUES['founded']); the
 *     page belt links no news item from one (page_belt.news_box), and no
 *     board that is on one, refused the last GitHub run or belongs to a
 *     company in Blocked boards (jobs_box: a company the Scrub tab's rule
 *     takes is held as the tab holds it, any other asked of the board's
 *     address with own=False, so a company held for another of its
 *     addresses - its website or where it posts - can keep a link to a board
 *     that refused nothing); records that will not read hold all of these
 *     (admin.DESK_UNREAD). Not yet asked (CLAUDE.md R2, Known gaps): the
 *     desk's other editors (the website editors, posts_at, the write-up,
 *     buyer and ownership editors, Confirm on the Founding year tab) and
 *     apply_web_rulings.apply_founded (the phone admin's founding years),
 *     and its other lists (Companies, profiles, leads, the conference tabs,
 *     desk.py's founded pile), which the page says of a person's typing in
 *     one sentence;
 *   - a refused board is unread / Unknown, never zero (build_board.read_board,
 *     refresh.check_company);
 *   - the headless browser opens an address only once it has been walked hop
 *     by hop (ats.resolve, or ats.follow in find_site_boards.land: every hop
 *     asked; a 401, 403 or challenge at its end refuses; a first 429 there
 *     holds the host and no browser opens, a 429 again refuses)
 *     and refused_earlier says nothing, before and after; each browser's
 *     route rule (render_fetch.route_rule for render_fetch and page_reader;
 *     the only_allowed of render_floor, discover_js and find_site_boards)
 *     asks may_ask and robots.allowed of every request the route sees
 *     (find_site_boards walks the page's later navigations, and a frame of
 *     the company's own, with land instead), and pass_through each redirect
 *     hop; service_workers="block", no_sockets,
 *     only_this_page, NO_WORKERS (no Worker, SharedWorker, worklet or
 *     WebTransport), NO_SPECULATION (no speculation rules a page's scripts
 *     add) and NO_UNROUTED (no WebRTC, fetchLater, WebSocketStream, shared
 *     storage, FedCM or ad auction, no window.open) in every crawling
 *     context, and every document handed over without its speculation rules
 *     (pass_through -> render_fetch.without_speculation_rules); a bare
 *     401/403 to any request but render_fetch.PASSIVE_KINDS, or a challenge
 *     (one the answer's headers carry - cf-mitigated, x-amzn-waf-action,
 *     SiteGround's sgcaptcha 202 - on any request, those kinds and every
 *     redirect hop included, note_refusal; on a document, a frame or a data
 *     answer, before the browser is given it, one in its status and headers
 *     and, where it is markup - a data answer only where it says it is HTML
 *     (_html_answer) - any robots.challenge knows in its first
 *     ats.CHALLENGE_SNIFF bytes, or a challenge title there
 *     (render_fetch.title_challenge_in: the first title, read as its comment
 *     says, and in XML - XHTML, SVG, a feed - every title, as written,
 *     _every_xml_title, that ends within those bytes, and as Chromium takes
 *     its text, _xml_title_texts, as it stood at each node in them too -
 *     read as each charset the answer names and as UTF-16 with no
 *     byte-order mark), tested in pass_through:
 *     _looks_into, _looked_at; the answer to any other kind - a script, a
 *     stylesheet, an image, media, a font, the rest - handed over as it came
 *     (where no redirect hop came before it), a header challenge on it
 *     refusing the host for every later request; and the top page's title
 *     once drawn, after its scripts ran: challenged(), challenge_seen()),
 *     refuses the host (note_refusal -> note_run_refusal -> ats.note_refused);
 *     a 429 stops the page's requests there and holds ats's gate
 *     (hold_browser_429 -> ats.hold_429). BENEATH ALL OF IT (2026-12-26,
 *     "comply with cloudflare"): every browser the crawler's scripts launch
 *     (render_fetch, render_floor, discover_js, find_site_boards,
 *     make_og_cards) gets render_fetch.launch_args() - its proxy a loopback
 *     port the process holds bound and never listens on, loopback addresses
 *     sent there too, WebRTC's UDP off - so the browser's own network stack
 *     reaches nothing, and the only requests that reach a site are the ones
 *     pass_through checked and sent through route.fetch, Playwright's own
 *     client, which takes no proxy from a switch (the self-test's own
 *     browsers run offline; its dead-proxy check's control is launched
 *     without launch_args on purpose). A request a page makes round the route
 *     fails on this machine. Measured 2026-12-26 (review round 9), five roads
 *     by which speculation rules reach the browser past the stripping and
 *     NO_SPECULATION - (a) a javascript: page's declarative shadow root, open
 *     or closed; (b) a document.write left open; (c) a page in ISO-2022-JP
 *     named by its meta tag; (d) an XSLT page; (e) a shadow root cloned from
 *     srcdoc, blob: or transformToDocument - and (f) a sendBeacon or
 *     keepalive fetch at pagehide or visibilitychange, from page.close() or a
 *     navigation: each of the 17 road pages, and each way of closing, sent 6
 *     connections without it and none with it, a proxy port that refuses at
 *     once included (render_fetch's NOT COVERED list; the public page says
 *     "five ways"; open problem co-browser-speculation-rules-unchecked,
 *     resolved). No stripping was added for them: launch_args is the
 *     guarantee, the stripping a courtesy;
 *   - every browser reader sends render_fetch.UA;
 *   - "What it reads" names every read of a company's site (review round 14,
 *     2026-12-27: the logo clause named less than fetch_logos asks, and the
 *     newsroom probe was not named): the logo read asks the address on file,
 *     its www or bare twin and then plain http only after an error that is no
 *     refusal (fetch_logos.fetch_one's attempts), at most two web app
 *     manifests (manifest_icons: the page's own, then /site.webmanifest and
 *     /manifest.json, the second only when the first named no icon) and at
 *     most 16 images, BLIND_PATHS last (candidates); a claimant's one logo
 *     address (logos.install); the careers finders' guesses
 *     (careers_rules.GUESS_PATHS, discover_ats.HOP_PATHS, the control address
 *     find_site_boards.CONTROL_PATH); link_check's plain http and www or bare
 *     twin, of a link that gave no answer and is not in REFUSALS; a
 *     newsroom's articles on the hosts fetch_profiles.same_site keeps (the
 *     newsroom's host name less www., its subdomains and the domain it is a
 *     subdomain of: links(), in visit's hop and in revisit_news; review round
 *     15, 2026-12-27: "the same site" said one host name), at every redirect
 *     hop too (fetch_profiles.newsroom_hop, asked by hop_articles - visit's
 *     and the probe's hop - and revisit_news: a hop off them is sent nothing,
 *     its robots.txt included, and the article is skipped, OFF_NEWSROOM, no
 *     refusal; review round 16, 2026-12-27: a release that 301'd to a wire
 *     was read there), and the hand-run newsroom reader's spot check
 *     (news_reader.spot_check: at most news_reader.SPOT articles, on the
 *     website's host less www. or a subdomain of it, at every hop too,
 *     SPOT_OFF_SITE; all three pinned on a fake web,
 *     selftest._article_redirects_stay); and the readers only a person
 *     runs, which no workflow runs: fetch_profiles.py --probe-news
 *     (PROBE_REQUESTS, PROBE_PATHS,
 *     PROBE_SUBDOMAINS, PROBE_SITEMAP_READS, PROBE_SITEMAP_PAGES),
 *     redirect_sweep.py, geocode_cities.py, read_page.py run from the command
 *     line (its read() is the weekly conference scrub's page reader, which
 *     the conference bullet covers), news_reader.py and the guessers
 *     find_websites.py, supplier_identity.py and resolve_org_sites.py. No
 *     workflow names one, and since review round 15 the code the workflows
 *     can reach is walked too (selftest._workflow_reach, wider than any run):
 *     it reaches no part of redirect_sweep.py, geocode_cities.py,
 *     resolve_org_sites.py or news_reader.py, nor the newsroom probe
 *     (probe_news, probe_one, probe_main) or find_websites.py's guessing
 *     (probe, main); supplier_identity.py is held by the workflows' words
 *     alone, since the walk reaches it through conference_intake's supplier
 *     export, which the scrub's floor intake turns off with --no-hq-export.
 * Change the code and this page together
 * (check_the_crawler_page_says_what_the_crawler_does pins the words and the
 * numbers and refuses the old wording; check_the_crawler_honours_robots_txt,
 * check_a_robots_txt_that_refuses_lets_nothing_out,
 * check_the_crawler_asks_robots_before_every_request,
 * check_a_refused_host_is_asked_nothing_more_this_run,
 * check_a_refusal_is_shared_by_every_step_of_the_run,
 * check_a_429_hold_is_honoured_by_the_jobs_later_steps,
 * check_a_long_retry_after_is_never_asked_early,
 * check_one_request_goes_out_when_a_429_hold_ends,
 * check_a_request_that_gets_no_answer_still_answers_the_gates_probe,
 * check_a_refusal_in_the_ledger_is_honoured_for_twenty_hours_by_every_job,
 * check_off_github_the_boards_records_refuse_a_host,
 * check_a_hand_run_reads_mains_ledger_without_fetching,
 * check_a_hand_run_sends_nothing_to_workday_rippling_or_gusto,
 * check_every_crawling_workflow_keeps_its_refusals_in_the_ledger,
 * check_the_board_sweep_machines_run_one_at_a_time_and_hand_on_their_refusals,
 * check_a_rescue_step_keeps_the_jobs_refusals,
 * check_a_refusals_ledger_holds_hosts_and_short_reasons_only,
 * check_the_desk_sends_no_person_to_a_site_that_refused_the_crawler,
 * check_a_board_on_a_host_refused_this_run_is_unread_never_zero,
 * check_every_redirect_hop_a_browser_takes_is_asked_first,
 * check_a_browser_refused_on_a_script_leaves_the_host_and_waits_out_a_hold,
 * check_a_browser_drops_a_request_while_its_hosts_one_probe_is_pending,
 * check_every_crawling_browser_blocks_service_workers_sockets_and_other_windows,
 * check_every_crawling_browser_context_runs_no_worker,
 * check_a_real_browser_we_launch_reaches_no_site_by_itself,
 * check_every_browser_we_launch_can_reach_no_site_by_itself,
 * check_a_browser_counts_an_xhr_403_and_a_siteground_202_as_refusals,
 * check_the_board_finder_in_a_real_browser_refuses_what_the_site_sent_not_what_it_drew,
 * check_a_note_from_a_refused_site_is_neither_taken_nor_applied,
 * check_a_founding_year_from_a_refused_site_is_not_kept,
 * check_the_scrub_and_blocked_tabs_send_no_person_to_a_refused_site,
 * check_the_page_belt_sends_no_person_to_a_company_the_scrub_tab_holds
 * and check_a_refusal_is_the_jobs_and_is_not_kept_for_good the behaviour).
 * The "Who runs it" paragraph holds the owner's own facts (2026-12-30): his
 * name, John West, and the address contact@sledjobs.com. Add nothing to it
 * that he has not given.
 *
 * SIGNING IS PAUSED (owner, 2026-12-23: "Pause signing until verified"): while
 * scripts/bot_auth.py's CLOUDFLARE_VERIFIED is "", nothing is signed and this
 * page must say so (bar the single test GET `bot_auth.py --try` sends on
 * purpose); when the owner turns it on, re-word "How to recognise it" and
 * this comment (check_the_crawler_page_says_which_requests_are_signed pins
 * both). The browser paragraph stays as it is then: bot_auth.install wraps
 * requests' HTTPAdapter.send alone, which the headless browser's requests
 * (Playwright's route.fetch) never pass through, so they would be unsigned
 * with the switch on too. And no request is ours by its User-Agent alone:
 * anyone can send the string, so the page says an unsigned one "can be ours"
 * (review round 10).
 */
import { NAME, SITE, DOMAIN } from "./_brand.js";
import { THEME_CSS, esc, themeOf } from "./_card.js";

export const UA = `Mozilla/5.0 (compatible; govtech-dock/1.0; +${SITE}/crawler)`;
export const BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 " +
  `(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 (compatible; govtech-dock/1.0; +${SITE}/crawler)`;
export const TOKEN = "govtech-dock";
export const DIRECTORY = "/.well-known/http-message-signatures-directory";
export const ISSUES = "https://github.com/westjw/govtech-dock/issues";
// the owner's own words, 2026-12-30 ("have it be my name, john west")
export const OPERATOR = "John West";
export const CONTACT = `contact@${DOMAIN}`;
const MAIL = `<!--email_off--><a href="mailto:${CONTACT}">${CONTACT}</a><!--/email_off-->`;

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
<p>${esc(NAME)} (<a href="/">${esc(DOMAIN)}</a>) is run by ${esc(OPERATOR)}. It is a job board for the
companies that sell to state and local government and education. Its crawler, <code>${TOKEN}</code>,
collects the roles those companies post so people can find them in one place.</p>
<p>To reach ${esc(OPERATOR)} about the crawler, write to ${MAIL}.</p>

<h2>What it reads</h2>
<ul>
<li>Public job boards and careers pages, and the public JSON feeds and APIs that job-board
platforms publish for them</li>
<li>Company newsrooms and press pages, the articles they link to on the newsroom's own host name
(less a leading <code>www.</code>), its subdomains and the domain it is a subdomain of (from
<code>news.example.com</code>, articles on <code>example.com</code> too), and the news feeds they
name on the company's website host name (less a leading <code>www.</code>) or its subdomains, each
followed through its redirects only while it stays on them; a feed of readers' comments is not
read. An article is followed through its redirects only while they stay on those hosts: one that
redirects anywhere else, to a press-release wire's site for one, is not followed there (nothing is
sent to that site) and is not read. And, only when a person runs that program by hand, up to two of
the articles a company's newsroom links to on its website's host name (less a leading
<code>www.</code>) or its subdomains, followed through their redirects only while they stay on those
hosts, to check the dates read off the newsroom</li>
<li>Conference and trade-show sites, and the sites of the associations that hold them</li>
<li>Company websites, to learn what a company does and to find its careers page: its home page and
some of the pages its own pages link to, its sitemap and the careers pages it lists, usual addresses
such as <code>/careers</code>, <code>/jobs</code>, <code>/about</code> and <code>/company</code>, and
one address no site has (<code>/zz-no-such-page-8471</code>), to tell whether a site answers every
address with a page</li>
<li>Company websites, to take a company's logo: the page at the address on file as its website (and,
only if it gives no answer at all or its redirects lead nowhere, the same at its <code>www</code> or
bare twin, then over plain http; never after a refusal); at most two web app manifests, those that
page names, wherever they are hosted, and then <code>/site.webmanifest</code> and
<code>/manifest.json</code> on the site, the second asked only when the first gives no icon; then, one
at a time until one is an image it can use, at most 16 addresses: the icons, logo images and share
images that page names and the icons its manifest names, wherever they are hosted, and after them
usual addresses on the site such as <code>/favicon.ico</code> and <code>/logo.png</code>. For a company
that has claimed its page on the board, also the one image at the address it gives as its logo</li>
<li>Once a week, and when a person starts that check by hand, each link the board publishes for a
company (its website, its careers page, where it posts its jobs), to check that it still leads where
it says; a link that gave no answer at all, or whose redirects lead nowhere, may be asked again over
plain http and at its <code>www</code> or bare twin, but never one that was refused or hung up</li>
<li>The home page of each company with no job board on file, only when a person runs that program by
hand, to see where its website now leads</li>
<li>Usual newsroom addresses on a company's site, only when a person runs that program by hand, to
find the newsroom of a company that has none on file: its sitemaps (those its <code>robots.txt</code>
names, <code>/sitemap.xml</code>, <code>/sitemap_index.xml</code> and the sitemaps an index lists, at
most four) and up to three newsroom pages they list; then 18 usual paths such as
<code>/newsroom</code>, <code>/news</code>, <code>/press</code> and <code>/blog</code>, and the
<code>blog.</code>, <code>news.</code>, <code>newsroom.</code> and <code>press.</code> subdomains of
its website; and a news feed a page it tried names. At most 24 requests a company to look (each
redirect hop one of them, <code>robots.txt</code> apart); a newsroom it finds is then read as
above</li>
<li>OpenStreetMap's public geocoder (Nominatim), only when a person runs that program by hand, to place
the cities that roles and conferences name; its <code>robots.txt</code> is asked first, like any other</li>
<li>Single public pages, picked by a person or by a session a person runs, read one at a time by hand,
to check a fact about a company (where it is based, when it was founded) or to cite as a source</li>
<li>Addresses guessed from the name of a company, or of an association that holds a conference (the
name in a few spellings, or its initials, with .com, .org, .io and the like), only in programs a
person runs by hand, to find which one is its website</li>
</ul>
<p>Only what is public. It never signs in, never fills in forms and never reads anything behind a login.</p>

<h2>How it behaves</h2>
<ul>
<li>Before each request it checks that address against the site's <code>robots.txt</code> and obeys
the answer; the copy of
<code>robots.txt</code> it checks against is never more than a day old. That holds for job-board APIs
and JSON feeds as much as for pages, for a search sent by POST, and at every redirect: each new
address is checked before it is requested. An address <code>robots.txt</code> closes is not
requested. A <code>Disallow</code> closes only the addresses it names; it is not a refusal of the
whole site.</li>
<li>It reads the answer to <code>robots.txt</code> itself, following RFC 9309 except where it is
stricter: RFC 9309 would let a crawler in after a 403 or a 429, and this one does not. A 200 gives the site's
rules. A 401, 404, 410 or any other 4xx but 403 and 429 means the file is unavailable: the site has
no rules for the crawler. A 403, or a challenge or CAPTCHA it recognises at any status, is the site
refusing it. A first 429 is waited out as below, and then <code>robots.txt</code> is asked once more;
a 429 again, or a <code>Retry-After</code> longer than five minutes, is the site refusing it. A server
error (5xx), any other answer, or no answer at all keeps the crawler off the site until a later ask is
answered otherwise. A redirect of <code>robots.txt</code> is followed one hop at a time, at most ten
hops. Each hop's address is checked first: one not written plainly (a backslash or an @ in its host
part, a control character, a path that climbs) is sent nothing and counts as no answer, which keeps
the crawler off the site whose <code>robots.txt</code> it was until a later ask is answered otherwise;
any other hop is asked at that site's own pace, and never of a site that has refused the crawler.</li>
<li>A site, to the crawler, is a host name. <code>www.example.com</code> and <code>example.com</code>
are one site, by http or https and at any port, and so are a name written in another script and its
<code>xn--</code> form (<code>b&uuml;cher.example.com</code> and
<code>xn--bcher-kva.example.com</code>); a different host name, such as
<code>jobs.example.com</code>, is a different site, and a refusal from one does not cover the
other.</li>
<li>It paces its plain requests (all but the headless browser's, below): each crawling program
starts its requests to one site at least half a second apart, longer where a site's 429 has asked
for it (below) and 30 seconds apart on Jobvite's feed host, and the boards Workday hosts share one
pace. It does not read a <code>Crawl-delay</code> line, which RFC 9309 does not define. Jobs that run at the same time keep their paces
apart.</li>
<li>When a site answers HTTP 429, the crawler's plain requests to it wait out the
<code>Retry-After</code> the site sends (15 seconds where it sends none), up to five minutes. When the
wait ends, one request goes to the site and the others wait for its answer, for at most half a minute;
after that the next one goes, again alone. A 429 once the wait has passed is a refusal, and so is a
<code>Retry-After</code> longer than five minutes, which is not waited out. The wait is kept for the
job: a later step of the same job waits it out too, and while it runs, or while that one request is
unanswered, the headless browser sends the site nothing. Another job, running at the same time, does
not know of the wait.</li>
<li>A site refuses the crawler when it answers 401 or 403, when it shows a challenge or CAPTCHA the
crawler recognises (Cloudflare's, SiteGround's, AWS WAF's, or another known challenge page:
Imperva's, PerimeterX's, DataDome's, Sucuri's or DDoS-Guard's) at any status, when it
answers 429 again once its wait has passed or asks for a wait longer than five minutes, or when its
<code>robots.txt</code> answers 403, a challenge or a 429 again (above); the headless browser reads
the answer to an image, a sound or video, or a font more narrowly (below). Then the crawler leaves
that site alone:
<ul>
<li>Within the job that met the refusal, at once: every step of that GitHub Actions job shares one
list of refused sites, and no step sends the site anything more: no page, feed, API, POST or
<code>robots.txt</code>.</li>
<li>Across jobs, for 20 hours: when the job's workflow commits its work, the sites refused in that
job are committed with it to a public ledger in the project's repository (<code>data/refusals/</code>,
one file per workflow, for add-company one per submission and for a board sweep one per machine): the host name, a fixed reason and the time, nothing else. Each GitHub Actions
job of the crawler takes that ledger from the main branch before its first request (if that fetch
fails, it keeps the copy it checked out) and sends nothing to a site noted there in the last 20 hours.
A job knows the ledger as main had it when the job began: a refusal that reaches main while it runs
holds from the next job on.</li>
<li>A board sweep's machines run one at a time, and each takes in, before it sends anything, the
refusals the machines before it handed back; a machine that cannot take them in reads nothing.</li>
<li>Some refusals reach the ledger late, or never: a board sweep's and the page-read trial's only
when a person adds them, and an add-company pull request's when it is merged; those of a job that ends
without committing (some failed runs, and an add-company run that opens no pull request, such as one
whose submitted site refused the crawler), or whose fold into the ledger fails, never do. Until they do,
they stay with the job that met them.</li>
</ul>
Once those 20 hours have passed (or, for a refusal that stayed with its job, once that job has ended),
a later GitHub Actions job may ask the site again, in the same way. It never tries to get past a
challenge it recognises; a challenge it does not recognise is read like any other page (in the headless
browser, that page's own scripts run). While
a refusal holds, it tries no other way in: no other address or endpoint on that host name, no other
form of its address, and not the headless browser. A run on another machine leaves the site alone as
far as that machine's copy of the records reaches (next).</li>
<li>Run by hand, off GitHub, it reads the person's copy of the repository: the ledger's entries from
the last 14 days (the main branch's, as that copy last fetched it from GitHub, beside its own) and
the refusals the board's own records show, however old, and it leaves all those sites alone. It
sends nothing to Workday's job-board hosts (that read is paused until Cloudflare authorizes the
crawler), nor to Rippling's or Gusto's hosted boards (<code>ats.rippling.com</code>,
<code>jobs.gusto.com</code>). It is stricter than that in places: a hand run also leaves alone, however
old the record, a site where the weekly conference scrub found <code>robots.txt</code> closing the
address it asked for or answering with an error, and a site the board's records show answering it a
429 even once, a 202 to its link check, a bot wall or a captcha. A hand run's own refusals do not reach the ledger. Programs run by hand on
one machine share the refusals they meet: a site one of them was refused is asked by none of the others
for 20 hours. The project's slash commands, which a person may run in a Claude Code session, tell that
session to read sites and job boards only through these same programs, never with its own fetch
tools.</li>
<li>The board does not take a refused site's pages from a person's browser instead. The work lists
its admin desk hands its capture extension, and its list of careers pages to check by hand, leave
such sites out, and its lists of blocked sites, and of blocked sources (sites it would cite that
turned its readers away), show their addresses without links. Its page capture, by which a person
saves a page from their own browser, refuses a page from such a site, or for a company whose site
refused the crawler, and keeps nothing of it; a job board pasted at the desk from such a site is
neither proposed nor added, and its Set board and Add board wire none for such a company; and when the
crawler's record of the sites that refused it cannot be read, those lists offer no site and the desk
takes no page or board. Where the desk checks an address against those sites, it holds back, as not
typed plainly, an address with the wrong slashes after its http: or https:, with a backslash, an @ or
a [ in its host part, or with dots from other scripts or invisible characters in its host name,
written out or percent-encoded, and it checks each site name in the form a browser sends it as well.
A job sent in through the board, by anyone or by the company itself, is not read from the company's
site: it is refused when its own link is on such a site, when the company is in that list of blocked
sites, or when its job board refused the crawler. The desk holds back some of what a person types,
too: a founding year entered at the desk for a company whose site refused the crawler, or with an
address on such a site given as where it was read, is not kept (its Founding year tab and its company
view take no source, so a year typed there is checked only against the company's own addresses), and
the desk's list of founding years to look up leaves those companies out; a founding year or location
an agent proposed is not kept either when a person accepts it at the desk for such a company, or when
it was quoted from such a site; a note the capture extension brings back from such a site, or for
such a company, is neither taken nor applied; and a company's card at the desk links no news item from such a site,
and no job board that is on such a site, belongs to a company in that list of blocked sites, or refused
the crawler when it last ran (a company whose website, or the place it posts its jobs, refused the
crawler can keep a link to a job board that refused nothing). What a person types into the desk's
other editors (a company's website, where it posts its jobs, its description and the like) is kept
without asking the crawler's record of refusals, and so is a founding year sent in from the board's
phone admin.</li>
<li>A company whose job board refused the crawler shows as not read, never as having no jobs.</li>
<li>Some pages show what the crawler reads only once their JavaScript runs. It opens those in a
headless browser, and only after a plain request for that address, every redirect hop checked, came
back without a 401, 403, 429 or challenge. The browser's request filter checks the requests the page
makes (the page itself, its frames, scripts, styles, images and data requests, and every redirect hop
of each) against <code>robots.txt</code>, and drops each one <code>robots.txt</code> closes, each one
to a site that has refused the crawler, and each one to a site whose 429 wait has not passed or whose
one request after the wait is unanswered; what the browser sends round the filter by itself reaches no
site (below). Those requests go out as the page makes them, not at the
plain requests' pace. It runs no service worker, Web Worker, shared worker or worklet, opens no
WebSocket, WebSocketStream, WebTransport or WebRTC connection, makes no fetchLater, shared-storage,
FedCM sign-in or ad-auction request, and loads nothing in a window the page opens. It takes the
speculation rules it finds out of each page before the browser reads it (the script and the
Speculation-Rules header), and stops a page's own scripts adding any through the usual calls. A page
can still get rules past both (we found five ways), and a page that is closing can still send a request
round the filter; neither reaches a site. And the browser cannot reach a
site by itself: it is started with its proxy set to an address on the same machine where nothing
listens, local addresses included, so anything a page finds a way to send round the filter fails
there, and only the requests the filter has checked, which it then sends itself, reach a site. A 401
or 403 to any request it makes, other than for an image, a sound or video, or a font, is a refusal
like any other, and so is a challenge the answer's headers announce (Cloudflare's, AWS WAF's or
SiteGround's) on any request at all, an image, a sound or video, or a font included. Before the
browser is given the page, one of its frames, or the answer to a data request (an XHR or a fetch),
the crawler reads that answer's headers for a challenge, and, where the answer says it is a web page
(for the page or a frame, any HTML or XML document, an SVG image or a feed among them),
its first 64 KB for a known challenge page's markings and for a known challenge's title as the
answer's first title (in an XML document, XHTML or not, as any of its titles), where that title ends
within those 64 KB; such a challenge is a refusal and is
never given to the browser, so its scripts do not run. The answer to any
other request, a script, a style sheet, an image, a sound or video or a font among them, is handed to
the browser as it came (unless a redirect led to it and it refused the crawler: then it is not handed
over at all); where its headers announce a challenge, the site is refused for every later request. A challenge known only by the title a page shows once it is drawn is a refusal too, found
only after the page's own scripts ran. A 429 stops that page's requests to that site and holds the
site as above.</li>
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
Cloudflare has verified the key, apart from a single test request we may send on purpose to
check it. Until then an unsigned request with this User-Agent can be ours (anyone can send it).</p>
<p>The headless browser's requests carry the <code>${TOKEN}</code> name too and are not signed, and
would not be once signing is turned on, which signs only the plain requests; so an unsigned request
with that User-Agent can still be ours.</p>

<h2>How to opt out</h2>
<p>Add this to your site's <code>robots.txt</code> and the crawler will stop reading it:</p>
<pre>User-agent: ${TOKEN}
Disallow: /</pre>
<p><code>robots.txt</code> is read per origin (scheme, host name and port), as RFC 9309 says, so put
it in the <code>robots.txt</code> of every host name you serve, the <code>www</code> one and the bare one
alike.</p>

<h2>Questions</h2>
<p>Write to ${MAIL}, or open an issue on the project's public repository:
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
