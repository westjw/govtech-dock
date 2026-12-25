# launchd jobs

Templates for the jobs that run on the owner's Mac. Each plist says in its own
header comment what it runs, when, and how to install it.

## com.sledjobs.workday: PAUSED since 2026-12-25

The owner, 2026-12-25: "comply with cloudflare, pause the mac workday read
until we are authorized".

Cloudflare's verified-bot review asked that the crawler not retry refused
targets from another machine or network. This job did exactly that: Workday
refused GitHub's runners, so from 2026-11-17 this job read every Workday board
from the Mac and pushed `data/workday_snapshot.json` for the GitHub crawl to
read instead.

So:

- the job is unloaded and disabled on the Mac;
- `scripts/workday_snapshot.py` refuses to run (it asks nothing, writes
  nothing and exits non-zero), so the job cannot read Workday even if it is
  loaded again by mistake;
- `.github/workflows/refresh.yml` no longer sets
  `GOVTECH_DOCK_WORKDAY_SNAPSHOT`: the nightly crawl asks Workday itself, like
  every other board, and a board Workday refuses reads as unread, never as
  zero roles.

Do not install or load `com.sledjobs.workday.plist`. The file is kept as a
record of what ran. The read comes back only when the owner says we are
authorized and adds an explicit switch for it.

## com.sledjobs.backup

Unchanged. It copies the board's own records from its own Cloudflare account; it crawls nothing.
