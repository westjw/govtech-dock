---
description: Research a govtech company and add it to the dock
argument-hint: <company name or URL>
---

Add $ARGUMENTS to the dock, reading every page only through the crawler's own
code. That code asks robots.txt first, at every redirect hop, leaves alone
every site that refused it (data/refusals/ and the board's records), sends the
crawler's one User-Agent, and sends nothing from this machine to Workday's job
boards, ats.rippling.com or jobs.gusto.com while they refuse it.

THE RULE (2026-12-26, the owner: "comply with cloudflare"; review round 10):
never open any site (the company's, a job board or any other) with WebFetch,
curl, a browser or any tool other than the scripts named below, and never use
WebSearch or a web search for a fact. The session opens no page itself. If a
script reports that a site refused or blocked the crawler, or could not read
it, that step stops there: the fact stays blank, and the owner is told. Never
try it another way.

1. `git pull --ff-only` first, so the ledger of refusals is main's.
2. `python scripts/add_company.py <the company's URL>` proposes the entry: its
   name, what it does, sector and category, and the job board it found and
   verified. If the URL is not known, ask the owner for it.
3. A fact the proposal lacks (HQ city/state, founding year) comes from the
   owner, or from one page read with `python scripts/read_page.py <url>`
   (robots.txt asked at every hop, every recorded refusal honoured), or is
   left blank. A page it answers REFUSED or UNREAD for is not read another
   way, and the fact stays blank. Say where each fact came from.
4. Check sector and category against `data/schema.json`. If nothing fits, STOP
   and ask the owner before inventing a new sector or category - house rule.
5. `python scripts/add_company.py <url> --write` appends the entry once it
   reads right. Do not hand-write an `ats` block for a board no script read.
6. `python scripts/selftest.py`, then `python scripts/refresh.py --company <id>`,
   then `python scripts/export_xlsx.py`.
7. Report back: what the company does, the facts and where each came from,
   its hiring status, and anything relevant to a SLED sales job hunt (fresh
   funding, NYC/Northeast presence, GTM team building out) that the pages read
   above say.
