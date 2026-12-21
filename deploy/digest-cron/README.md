# sledjobs-digest-clock: the morning digests' alarm clock

A Cloudflare Worker with two Cron Triggers and no address. At 06:30 New York
time, Monday to Friday, it asks GitHub to run `.github/workflows/digest.yml`
(workflow_dispatch on `main`), which sends the alert digests from the board
last night's crawl committed. GitHub's own schedule starts runs hours late
(refresh.yml's runs of 2026-12-05 to 12-10 started 9 to 16 hours after their
time), so the clock lives here and GitHub only does the work.

- `clock.js`: New York time by the US daylight-time rule, the send-hour test
  and the request to GitHub. `worker.js`: the scheduled handler.
- `wrangler.toml`: triggers at 10:30 and 11:30 UTC on weekdays. One of the two
  is 06:30 in New York (10:30 in summer, 11:30 in winter); the Worker logs the
  other and does nothing.
- One secret, `GITHUB_DISPATCH_TOKEN`. Until it is set the Worker logs that it
  is off and asks nothing, and nothing changes for subscribers.
- Checked by `scripts/selftest.py` (`check_the_morning_clock_keeps_eastern_time`
  through `scripts/digest_clock_harness.mjs`): every half hour of 2026-2032
  against Python's America/New_York, the two triggers, and what GitHub is
  asked.

Sending itself is decided in `scripts/send_digests.py`: the repository
variable `MORNING_DIGESTS` says whether the morning or the nightly sends, and
each run claims the day with the tag `digests/<date>` before the first mail,
so a second run (this Worker retrying, the fallback schedule, a run by hand)
sends nothing. See DEPLOY.md §3g, "Morning digests".

## Deploying it (the owner, about 10 minutes)

1. **The GitHub token.** github.com → your picture → Settings → Developer
   settings → Personal access tokens → **Fine-grained tokens** → Generate new
   token. Name: `sledjobs-digest-clock`. Expiration: a date you will renew
   (a year; put the renewal in your calendar). Repository access: **Only
   select repositories** → `govtech-dock`. Permissions → Repository
   permissions → **Actions: Read and write** (Metadata: Read-only is added by
   itself). Nothing else. Generate, and copy it once.
2. **Deploy the Worker** from this folder, on your Mac:

   ```
   cd deploy/digest-cron
   npx wrangler login          # once, if wrangler has never signed in here
   npx wrangler deploy
   npx wrangler secret put GITHUB_DISPATCH_TOKEN
   ```

   The last command asks for the value: paste the token there, never into a
   chat or a file. (Dashboard instead of the last line: Workers & Pages →
   `sledjobs-digest-clock` → Settings → Variables and Secrets → Add → type
   **Secret**, name `GITHUB_DISPATCH_TOKEN`.)
3. **Check it.** Workers & Pages → `sledjobs-digest-clock` → Settings →
   Trigger events shows the two crons. After the next weekday 06:30 New York
   time: the Worker's Logs say `asked GitHub to run digest.yml (HTTP 204 ...)`
   and GitHub → Actions → **morning-digests** has a run started by
   workflow_dispatch at about 06:31. While `MORNING_DIGESTS` is unset that
   run is a dry run: it lists who would be mailed and mails nobody.

When the token expires the Worker's runs fail (GitHub answers 401) and the
weekday's digests come from digest.yml's fallback schedule, later, whose run
then fails on purpose so you hear about it. Make a new token (step 1) and put
it in with step 2's last command.

To turn it off: Workers & Pages → `sledjobs-digest-clock` → Settings →
Trigger events → delete both, or delete the Worker. digest.yml's fallback
schedule keeps sending (later in the morning) while `MORNING_DIGESTS` is 1;
set that variable to anything else to hand sending back to the nightly.
