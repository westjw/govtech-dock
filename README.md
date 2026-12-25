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

python scripts/selftest.py      # offline sanity check (data + classifier)
python -m http.server 8000      # then open http://localhost:8000  <- the site
python scripts/refresh.py       # re-check every company's job board (~2 min)
python scripts/export_xlsx.py   # regenerate the classic 6-tab spreadsheet
```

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
  included, a POST search included, and at every redirect hop.
- It paces each host and honours a 429's `Retry-After` (up to five minutes)
  once, from the same machine; the hold is shared by the job's later steps.
- A refusal (a 401/403, a 429 again after its wait, a `Retry-After` longer
  than five minutes, `robots.txt` itself answering 401/403/429, a bot
  challenge) leaves that host alone for the rest of the GitHub Actions job:
  its steps share one list (`GOVTECH_DOCK_REFUSED_HOSTS`), which is not kept
  after the job, so a later scheduled run may ask again. No other machine,
  network, browser or address form is tried, and the company reads
  **Unknown**, never "None found". A host is its name: the www twin, http and
  a port are the same host. A `robots.txt` `Disallow` is not a refusal of the
  host: it closes only the addresses it names.
- A page is rendered in a headless browser only when it answered normally but
  draws its jobs with JavaScript; the browser asks `robots.txt` for every
  request and redirect hop it makes, and runs no service worker or WebSocket.
- Workday refuses GitHub's runners. Its read from the owner's Mac is **paused**
  (since 2026-12-25) until Cloudflare authorizes the crawler, so Workday boards
  read Unknown until then.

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

## Putting it on GitHub (site + weekly auto-refresh)

1. Create a new GitHub repo and push this folder to `main`.
2. **Settings → Pages** → Source: *Deploy from a branch* → `main` / `/ (root)`.
   Your site appears at `https://<you>.github.io/<repo>/`.
3. **Settings → Actions → General → Workflow permissions** → select
   *Read and write permissions* (the weekly job commits refreshed data).
4. Done. `.github/workflows/refresh.yml` runs every Monday morning (and on
   demand via the Actions tab → *weekly-refresh* → *Run workflow*), refreshes
   hiring data, regenerates the spreadsheet, and commits the diff.

## Working on this repo with Claude Code

Open the folder and run `claude`. `CLAUDE.md` gives it the house rules, and
three slash commands are included:

- `/refresh` — run the refresh, then summarize what changed in plain English
- `/add-company <name or URL>` — research a company, verify facts, add it to
  the right sector/category, find its ATS
- `/discover-ats` — work through the companies marked `unknown`/`html` and
  upgrade them to structured ATS entries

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

- Founding years for the youngest startups are best-effort from press coverage.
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
