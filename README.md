# SLED JOBS

Open roles at technology companies that serve state and local government and education.

A public job board for people looking for govtech companies or roles, and for
the companies hiring them, with the map of companies behind it: who they are,
what they sell, and **who's hiring right now**. The jobs list opens on SLED roles
of every kind, not only sales; the quota-carrying sales roles are one filter. Live
at the domain named in `data/brand.json`. Started as a spreadsheet built in Claude
Cowork; this repo is the app: a JSON database, a static site, and a deterministic
refresh engine.

The name, tagline, domain and palette live in `data/brand.json` and nowhere
else. (The git remote is still `westjw/govtech-dock`; that is an identifier,
not the product's name.) Sectors and categories live in `data/schema.json`;
run `python3 scripts/coverage.py` for the live company and board counts rather
than quoting a number from a document.

## Quickstart

```bash
pip install -r requirements.txt

git pull --ff-only              # first: main's ledger of refusals (data/refusals/)
python scripts/selftest.py      # offline sanity check (data + classifier)
python -m http.server 8000      # then open http://localhost:8000  <- the site
python scripts/refresh.py       # re-check every company's job board (~2 min)
python scripts/export_xlsx.py   # regenerate exports/GovTech_Company_Tracker.xlsx (All companies + a tab per sector)
```

A run by hand honours every refusal the crawler has on record (2026-12-25,
the owner: "comply with cloudflare"). Off GitHub Actions, every script that
crawls reads the public ledger `data/refusals/` - every entry of the last 14
days, your checkout's copy and `origin/main`'s as your last fetch left it
(nothing is fetched for you: run `git fetch` first, or `git pull --ff-only` as
above) - and the board's recorded refusals, whatever their age (`board.json`'s
unreadable refusals, refusing hiring notes, `link_health.json`, the conference
scrub's tries whatever their rest, the
profile reader's pages, the logo log, the supplier check, the Blocked boards
queue where its note says a refusal, `blocked_sources.json`), and never asks a
refused site again: not by another address form, endpoint or browser. Records
that will not read stop every request until they do. It sends nothing at all
to Workday's job-board hosts (`*.myworkdayjobs.com`, `*.myworkdaysite.com`:
the Mac's Workday read is paused until Cloudflare authorizes the crawler),
`ats.rippling.com` or `jobs.gusto.com`. Hand-run scripts on one machine share
the refusals they meet through one file outside the checkout
(`govtech-dock/refused-hosts.json` in your cache folder, `~/.cache` or
`$XDG_CACHE_HOME`), kept 20 hours: a site one script was refused is asked by
none of the next. A hand run's own refusals are not folded into the public
ledger. The slash commands below read only through these scripts, never with
WebFetch, curl or a browser.

The site is 100% static — it reads `data/*.json` client-side. Serve the repo
root (any static server works); opening `index.html` via `file://` won't load
data because of browser fetch rules.

## How the refresh works

`scripts/refresh.py` is **deterministic — no AI calls**. For each company,
`data/companies.json` records which applicant-tracking system (ATS) it uses:

| ats.type | How it's read |
|---|---|
| `ashby`, `greenhouse`, `lever`, `workable`, `recruitee`, `breezy`, `smartrecruiters`, `bamboohr`, `workday` | official public JSON APIs |
| `rippling`, `jazzhr` | server-rendered boards, parsed |
| `html` | careers page fetched and text-scanned (weakest signal — a `Yes` gets a `[page scan - verify]` note) |
| `unknown` | skipped; listed at the end of each run as "needs ATS discovery" |

How the crawler behaves (2026-12-25, the owner: "comply with cloudflare"; the
public page is `functions/crawler.js`, served at `/crawler`):

- It asks `robots.txt` before **every** request, the JSON APIs and feeds above
  included, a POST search included, and at every redirect hop, against a copy
  at most a day old. The headless browser is no exception: it reaches no site
  by itself (below).
- It reads `robots.txt` itself, following RFC 9309 except where it is
  stricter (`scripts/robots.py`; the
  owner's Ashby ruling, 2026-12-25): a 401, 404, 410 or any other 4xx but 403
  and 429 is no rules; a 403 or a challenge is the site refusing us; a first
  429 is held for its wait and then asked once more, a 429 again (or a wait
  longer than five minutes) refusing; a 5xx, any other answer or none keeps
  the host out until a later ask is answered otherwise.
- It paces its plain requests to each host (one process's requests to a host
  start at least half a second apart, longer where a site's 429 has asked for
  it and 30 seconds apart on Jobvite's feed host; Workday's tenants share one
  pace; no `Crawl-delay` line is read) and honours a 429's `Retry-After`
  (15 seconds where it names none, up to five minutes); when the wait ends one
  request asks again and the others wait for its answer, at most half a
  minute. The hold is shared by the job's later steps, not by other jobs.
- A refusal (a 401/403, a 429 again after its wait, a `Retry-After` longer
  than five minutes, `robots.txt` answering 403, a challenge or a 429 again,
  or a challenge or CAPTCHA it recognises at any status - `robots.challenge`:
  Cloudflare's, SiteGround's, AWS WAF's, or a known vendor's challenge page;
  one it does not recognise is read like any other page) leaves that host
  alone at once for the rest of the GitHub Actions job: its steps share one list (`GOVTECH_DOCK_REFUSED_HOSTS`).
  Before the workflow commits, `scripts/refusals_ledger.py --merge` folds the
  list's hosts and fixed reasons into the public ledger
  `data/refusals/<workflow>.json`; each crawling GitHub Actions job takes
  main's ledger before its first request (keeping the copy it checked out if
  that fetch fails) and leaves every host noted there alone for 20 hours
  (`ats.REFUSED_FOR`). A board sweep's machines run one at a time and hand
  their refusals on; the sweep's and the page-read trial's reach `data/` only
  when a person adds them, an add-company pull request's when it is merged,
  and a job that commits nothing, or whose fold fails (only a warning), keeps
  its refusals to itself. No other address form, endpoint or browser is
  tried, and the company reads **Unknown**, never "None found". A host is its
  name: the www twin, http, a port, and a name in another script and its
  `xn--` form are the same host. A `robots.txt`
  `Disallow` is not a refusal of the host: it closes only the addresses it
  names.
- A page whose content is drawn by JavaScript is opened in a headless browser
  only after a plain request for it came back without a 401, 403, 429 or
  challenge (a first 429 holds the host and opens no browser). Its requests
  go out as the page makes them, not at the plain requests' pace; the
  browser's route asks `robots.txt` for every request it sees and every
  redirect hop, drops requests to a refused host, to one under a 429 wait or
  whose one request after the wait is still out, treats a 401/403 to any
  request but an image, media or font as the host refusing, and so a
  challenge the answer's headers announce (Cloudflare's, AWS WAF's,
  SiteGround's) on any request, images, media and fonts included. The page,
  a frame and an XHR's or fetch's answer are read before the browser is
  given them - the headers, and where the answer says it is HTML (for the
  page or a frame, HTML or any XML, an SVG image or a feed among them) its
  first 64 KB, for a known challenge page or a challenge title as its first
  title (in an XML document, XHTML or not, as any of its titles), where that
  title ends within those 64 KB - and such a challenge is never given to the browser; any
  other answer (a script, a style sheet, an image, media, a font) is
  handed over as it came (unless a redirect led to it and it refused the
  crawler: then it is not handed over at all), a challenge in its headers
  refusing the host for every later request; and a challenge title
  seen only once the page is drawn refuses it too, after the page's scripts
  ran. It runs no service worker, Web Worker, shared
  worker or worklet, opens no WebSocket, WebSocketStream, WebTransport or
  WebRTC connection, makes no fetchLater, shared-storage, FedCM or
  ad-auction request, opens no other window, and takes the speculation rules
  it finds out of each page. Beneath all of that it reaches no site by
  itself: every browser the crawler's scripts launch gets
  `render_fetch.launch_args()`, a proxy on the same machine where nothing
  listens (local addresses too) and WebRTC's UDP off, so the only requests
  that reach a site are the ones the route checked and sent itself.
  Measured 2026-12-26: five ways a page still gets speculation rules to the
  browser (a `javascript:` page's declarative shadow root, a
  `document.write` left open, an ISO-2022-JP page, an XSLT page, a cloned
  shadow root) and a beacon or keepalive fetch a closing page sends - 17
  pages and both ways of closing - each made 6 connections without it and
  none with it.
- Workday is asked from GitHub like any other board, and has been refusing
  GitHub's runners; a board it refuses reads Unknown. Its read from the
  owner's Mac is **paused** (since 2026-12-25) until Cloudflare authorizes the
  crawler.
- The desk's capture extension's work lists and its Scrub tab leave a site
  that refused the crawler out, and Blocked boards and Blocked sources show
  such sites' addresses without a link. The Ask box proposes no board from
  one, and Add board and Set board (which Paste an ATS saves through) wire
  none from one or for a company whose site refused the crawler; a capture
  from one (or for such a company, or one that names no page) is refused,
  nothing written; a job sent in through the board, or a company's own
  claim, is refused for its link, Blocked boards or a refused board, not for
  the company's website. Where the desk asks of an address it checks each
  host name in the form a browser sends it, and holds one with the wrong
  slashes after `http:` or `https:`, a backslash, `@` or `[` in its host
  part, or dots from other scripts or invisible characters in its host,
  written out or percent-encoded, as not typed plainly. A task note from such
  a site (or for such a company) is neither taken nor applied; a founding
  year entered at the desk for such a company, or with an address on such a
  site given as where it was read, is not kept (the Founding year tab and
  the company view take no source, so a year typed there is checked only
  against the company's own addresses), nor is an agent's founding year or
  location accepted at the desk for such a company or quoted from such a
  site, and the Founding year tab lists no such company; the page belt
  links no news item from one, and no board that is on one, belongs to a
  company in Blocked
  boards or refused the last GitHub run (a company held for another of its
  addresses, its website or where it posts, can keep a link to a board that
  refused nothing).
  Where the crawler's record of refused sites cannot be read, those lists
  offer no site and the desk takes no page or board. The desk's other
  editors (website, posts-at, write-up, buyer, ownership) keep what a person
  types without asking it, the daily run applies the founding years sent
  from the phone admin without asking it either, and its Companies list,
  profiles, leads and conference tabs still link websites (CLAUDE.md, R2's
  Known gaps).

Titles are classified by `scripts/classify.py` into **Yes** (quota-carrying
field sales: AE, Sales Executive, Territory Manager, Regional Sales Manager…),
**Sales (non-AE)** (SDR/BDR/CS/leadership only), **None found**, or **Unknown**
(board unreadable). Every run writes:

- `data/hiring_history/YYYY-MM-DD.json` — dated snapshot (never edit these)
- `data/latest_diff.json` — what changed vs. the previous snapshot
- `data/companies.json` — updated `hiring` block per company
- `data/meta.json` — run metadata

The site's "Changes since last run" panel and the diff printed at the end of
each run are the real signal: *a company that just opened AE reqs is a warm
door.*

## Putting it on GitHub (site + daily auto-refresh)

1. Create a new GitHub repo and push this folder to `main`.
2. **Settings → Pages** → Source: *Deploy from a branch* → `main` / `/ (root)`.
   Your site appears at `https://<you>.github.io/<repo>/`.
3. **Settings → Actions → General → Workflow permissions** → select
   *Read and write permissions* (the daily job commits refreshed data).
4. Done. `.github/workflows/refresh.yml` is scheduled for 05:23 UTC every day (GitHub
   often starts it hours later; and on
   demand via the Actions tab → *daily-refresh* → *Run workflow*), refreshes
   hiring data, regenerates the spreadsheet, and commits the diff.

## Working on this repo with Claude Code

Open the folder and run `claude`. `CLAUDE.md` gives it the house rules, and
three slash commands are included. Each reads sites and job boards only
through the crawler's own scripts (robots.txt first, every recorded refusal
honoured), never with the session's own fetch tools:

- `/refresh` — run the refresh, then summarize what changed in plain English
- `/add-company <name or URL>` — propose a company through
  `scripts/add_company.py`, take a fact it lacks from the owner or from one
  page read with `scripts/read_page.py` (or leave it blank), add it to the
  right sector/category
- `/discover-ats` — work through the companies marked `unknown`/`html` with
  `scripts/discover_ats.py` and upgrade them to structured ATS entries

Each command must be a file (not a link) holding the text recorded for it in
`scripts/approved_commands.json`, in printable ASCII, tabs, line breaks and,
above U+007F, only en and em dashes, curly quotes and the ellipsis:
`scripts/selftest.py` fails a command that is edited or added, printing the
change, until a person has read the whole command again and recorded its new
text there, and fails a removed one, naming its entry, until that entry is
taken out.

## Data model (`data/companies.json`)

```jsonc
{
  "id": "flock-safety",            // stable slug
  "name": "Flock Safety",
  "website": "https://www.flocksafety.com",
  "location": "Atlanta, GA",
  "year_founded": 2017,
  "sector": "Public Safety",        // must exist in data/schema.json
  "category": "Police",             // must be a category of that sector
  "description": "License plate readers, gunshot detection, ...",
  "ats": { "type": "ashby", "ref": "flock safety" },
  "hiring": { "status": "Yes", "note": "...", "roles": [...], "checked": "2026-08-16" }
}
```

`data/schema.json` is the single source of truth for sector/category names and
the spreadsheet tab colors. Add a sector or category there first; `selftest.py`
enforces consistency.

## Caveats

- Founding years for the youngest startups are best-effort. Since 2026-12-26
  a session adding a company takes one from the owner or from one page read
  with `scripts/read_page.py`, never from a web search (/add-company), or
  leaves it blank.
- `html`-type checks are text scans, not structured data — treat their "Yes"
  as a lead, not a fact, until upgraded via `/discover-ats`.
- A page scan can only prove *presence*. Finding no AE role on an `html` page
  means "we couldn't read this board", not "this board is empty", so it is
  reported as **Unknown**, never "None found". "None found" from a page scan
  requires the page to say so outright ("no open positions"). This is why
  Unknown is large (55) — those are boards to fix, not companies to skip.
- A handful of boards (BurnBot, Vantiq, NEOGOV, Paymentus…) are JS-walled with
  no public API found yet; they stay "Unknown" until someone finds their ATS.
- Snapshots are keyed by date, so a second run on the same day would overwrite
  the first. `refresh.py` refuses to do that unless you pass `--force`, in
  which case the earlier run becomes the diff baseline.
