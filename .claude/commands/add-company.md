---
description: Research a govtech company and add it to the dock
argument-hint: <company name or URL>
---

Add $ARGUMENTS to the dock, reading the company's own site and job board only
through the crawler's own code. That code asks robots.txt first, leaves alone
every site that refused it (data/refusals/ and the board's records), sends the
crawler's one User-Agent, and sends nothing from this machine to Workday's job
boards, ats.rippling.com or jobs.gusto.com while they refuse it.

THE RULE (2026-12-26, the owner: "comply with cloudflare"): never open the
company's site, its careers page or any job board with WebFetch, curl, a
browser or any tool other than the scripts named below. If the script reports
the site refused or blocked the crawler, stop and tell the owner; never try
it another way.

1. `git pull --ff-only` first, so the ledger of refusals is main's.
2. `python scripts/add_company.py <the company's URL>` proposes the entry: its
   name, what it does, sector and category, and the job board it found and
   verified. If the URL is not known, ask the owner for it.
3. Facts the proposal lacks (HQ city/state, founding year) may come from web
   search results and press coverage on other sites, never from the company's
   own site or job board by another tool. Note best-effort years honestly.
4. Check sector and category against `data/schema.json`. If nothing fits, STOP
   and ask the owner before inventing a new sector or category - house rule.
5. `python scripts/add_company.py <url> --write` appends the entry once it
   reads right. Do not hand-write an `ats` block for a board no script read.
6. `python scripts/selftest.py`, then `python scripts/refresh.py --company <id>`,
   then `python scripts/export_xlsx.py`.
7. Report back: what the company does, the verified facts, its hiring status,
   and anything relevant to a SLED sales job hunt (fresh funding, NYC/Northeast
   presence, GTM team building out).
