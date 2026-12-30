# WITHDRAWN 2026-12-26: the company lookup prompt

This file held a prompt for a chat model to research one company and fill in
its card. It had the model open the company's site, its careers page and its
job board with the model's own browsing, which asks no robots.txt for this
crawler and honours none of the refusals this crawler has recorded. The
owner's 2026-12-25 "comply with cloudflare" rules that out (CLAUDE.md, R1 to
R3).

Use instead, each of which reads through the crawler's own code (robots.txt
asked at every hop, every recorded refusal honoured):

- `python3 scripts/add_company.py <url>` proposes a company, and
  `python3 scripts/add_company.py <url> --write` adds it;
- `python3 scripts/read_page.py <url>` reads one page;
- the `/add-company` command does both in a Claude Code session.

A page any of these reports as refused, closed by robots.txt or not read is
not read another way. The old text stays in git history.
