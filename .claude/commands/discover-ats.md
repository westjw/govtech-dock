---
description: Upgrade companies with weak or missing ATS entries to structured API checks
---

Work through the data-quality backlog, reading only through the crawler's own
code. That code asks robots.txt first, leaves alone every site that refused it
(data/refusals/ and the board's records), sends the crawler's one User-Agent,
and sends nothing from this machine to Workday's job boards, ats.rippling.com
or jobs.gusto.com while they refuse it.

THE RULE (2026-12-26, the owner: "comply with cloudflare"): never open a
company's site, its careers page or any job board with WebFetch, curl, a
browser or any tool other than the scripts named below - not to look, not to
confirm, not to read what a refused site says. A company the scripts report
as refused or blocked is skipped, never tried another way.

1. `git pull --ff-only` first, so the ledger of refusals is main's.
2. List companies where `ats.type` is `unknown`, plus any `html` entries whose
   hiring note says `[page scan - verify]`. Write their ids, one per line, to
   a scratch file outside the checkout.
3. `python scripts/discover_ats.py --only <that file>` finds and verifies a
   board for each, through the crawler's code; add `--write` once the
   proposals read right. `python scripts/discover_ats.py --review` lists boards
   that read fine but whose slug did not match, and `--confirm <id>` accepts
   one. Do not guess a board the script did not find, and do not edit an
   `ats` block by hand to a board no script read.
4. `python scripts/selftest.py`, then `python scripts/refresh.py --company <id>`
   for each upgraded company.
5. Report the before/after count of structured-API companies, and list the
   companies skipped because their site refused the crawler.
