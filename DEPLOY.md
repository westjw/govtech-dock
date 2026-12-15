# Putting SLED JOBS live — the owner's 15 minutes

Everything below needs your accounts and your card, which is why it is yours.
Everything after it is already automated.

The product is **SLED JOBS** and the domain is **`sledjobs.com`**, bought
2026-09-02. `solesourcejobs.com` is being kept for a separate FEDERAL hiring
board. `data/brand.json` is where the name and domain are written down, and
`functions/_brand.js` restates the four values a Cloudflare Function needs —
change the domain in both or `scripts/selftest.py` fails the build. The GitHub
repo stays `westjw/govtech-dock`; renaming it would break every URL below.

## 1. Cloudflare account and domain (~10 min)
1. <https://dash.cloudflare.com> → sign up (free plan is fine).
2. **Domain Registration → Register Domain** → buy the name.
   Done: `solesourcejobs.com` (2026-08), `sledjobs.com` (2026-09-02). The
   board runs on the second; the first is held for a federal board.

## 1b. Moving the site to sledjobs.com (done in code 2026-09-02; the dashboard half is yours)

The repository already says `sledjobs.com`. What is left is three things in
the Cloudflare dashboard, **in this order**, because step 2 is a security step.

**Known before you start**, checked 2026-09-02: `sledjobs.com` is already on
Cloudflare nameservers (`theo` and `adele`, the same pair as the old domain),
so the zone is in your account and Cloudflare writes the DNS itself. It has no
A or CNAME record yet, so it currently resolves to nothing. Nobody can reach
it until step 1.

1. **~~Pages → Custom domains~~ — DONE, verified 2026-09-03.** `sledjobs.com`
   and `www.sledjobs.com` both resolve to Cloudflare proxy IPs and serve this
   Pages project (HTTP 200, the board's own markup, the same deployment stamp
   as the old domain), and `solesourcejobs.com` is still attached on its own
   IPs so every alert link already mailed still resolves. Commits pushed on
   2026-09-03 appeared on `sledjobs.com/c/axon` about twenty seconds later,
   which only happens through an attached custom domain.

   **THE PARAGRAPH BELOW WAS STALE FOR A DAY AND WAS COPIED INTO A TO-DO LIST
   TWICE**, alongside step 2, which was also already done. Both were written
   before the work happened and neither was re-checked. Verify with step 3's
   two curls before believing any status in this file: this project's own rule
   is that a document is not evidence, and that applies to this document.

   The original instructions, kept for the next hostname: dash.cloudflare.com → **Workers & Pages** →
   the Pages project (`solesource`) → **Custom domains** → *Set up a custom
   domain* → type `sledjobs.com` → **Activate domain**. Because the zone is in
   the same account, Cloudflare creates the record itself — there is no DNS
   step for you. Repeat for `www.sledjobs.com` if you want www to answer.
   **Leave `solesourcejobs.com` attached.** Alert emails already sent carry
   `solesourcejobs.com/alerts?t=…`, and detaching it breaks them.

2. **~~EXTEND ACCESS TO THE NEW HOSTNAME~~ — DONE, verified 2026-09-03.**
   All three hostnames answer `/admin` with a 302 to the same Access
   application: the `aud` claim in the redirect token is identical
   (`80b769d2…`) on `solesourcejobs.com`, `sledjobs.com` and
   `www.sledjobs.com`, while the `hostname` claim differs per host. Following
   the redirect returns an Access login page carrying no admin markup. A
   Pages custom domain inherits the project's Access policy, so adding the
   domains covered this; the step below was never needed and this file said
   otherwise for a day. **Re-verify with the curl in step 3 after adding any
   new hostname** rather than trusting this paragraph.

   The original instruction, kept because it is what to do if a future
   hostname ever answers 200: your Access application
   is scoped to `solesourcejobs.com` — verified live: a request to
   `/admin` there redirects to `solesource-c6g-pages.cloudflareaccess.com`
   with `hostname: solesourcejobs.com` in the token. **A new custom domain is
   NOT covered by it.** Until you do this, `sledjobs.com/admin` is reachable
   by anyone.
   Zero Trust → **Access → Applications** → open the existing application →
   **Add a domain / hostname** → `sledjobs.com`, path `admin` → save. Keep the
   old hostname on the same application; one application can hold both.
   Writes would still be refused without Access headers — the ruling endpoint
   fails closed — but the queue pages would be readable, so do not leave a gap.

3. **Verify, from any machine:**
   ```
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/          # expect 200
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/admin     # expect 302
   ```
   200 then 302 means the site is live and the admin is behind Access. A 200
   on the second is the gap in step 2.

**The sending address moved late on 2026-09-02 (2026-09-03 UTC, commit 6168048).** Resend verified `sledjobs.com`
(SPF and DKIM added in Cloudflare DNS for the new zone) and `from_email` in
`data/brand.json` and `FROM` in `functions/_brand.js` were changed together
and pushed. Nothing here still sends from solesourcejobs.com.

**Since 2026-12-14 the old name serves nothing** (owner: "Redirect it to
sledjobs.com and lock its mail records now"): the code sends every request
on it to the same address on sledjobs.com, and its mail records are yours
to lock (§2b). **`www.sledjobs.com` is redirected the same way** (301 for a
read, 308 for anything else, same path and query, to `https://sledjobs.com`;
`movedHost()` in `functions/_middleware.js`): leave it attached as a custom
domain, so the redirect has somewhere to run. Check:
`curl -sI https://www.sledjobs.com/c/axon | grep -i '^location'` shows
`https://sledjobs.com/c/axon`.

**Later, when the federal board takes solesourcejobs.com**, remove it from
this Pages project's custom domains first, and take the §2b mail lock off.
Every alert link already mailed breaks at that moment; one confirmation
email has ever been sent, so that is one address.

## 1c. The pages.dev alias was never behind Access — and now it does not matter

Measured 2026-09-25: `https://solesource-c6g.pages.dev/admin/`,
`/admin/data.json`, `/admin/rulings.json` and `/admin/users.json` all answered
**200 with no sign-in**, while the same paths on `sledjobs.com` 302'd to
Access. §1b's claim that a custom domain "inherits the project's Access
policy" is true of the custom domain and false of the `*.pages.dev` alias
(and of preview deployments). Re-measured 2026-10-05: per-deployment and
preview URLs now answer a sign-in from a separate `*.solesource-c6g.pages.dev`
application. The production alias still answers without one.

The fix is in code, so it holds on every hostname: `functions/admin/
_middleware.js` verifies the Access JWT (`Cf-Access-Jwt-Assertion` header or
the `CF_Authorization` cookie) against
`https://solesource-c6g-pages.cloudflareaccess.com/cdn-cgi/access/certs`,
requires the application audience
`80b769d2980cc241d0df575dd9fc1f67d68c6e23eb2e3065396e6ecac95cead9`, and
refuses everything else. Verified after deploy: pages.dev answers **403**,
sledjobs.com still redirects to Access, `whoami` still answers.

Two things to know:

- **If the Access application is ever recreated, its AUD changes** and every
  admin request answers 403 naming the variable. Zero Trust → Access →
  Applications → the app → Overview → *Application Audience (AUD) Tag*; set
  it as the Pages variable `ACCESS_AUD` (and `ACCESS_TEAM_DOMAIN` if the team
  domain changes). No redeploy of code is needed, but a Function reads a new
  variable only after the next deployment (§3b).
- **Optionally also add the alias to the Access application** in the
  dashboard. Belt and braces; the middleware no longer depends on it.

## 2. Pages project (~3 min)
1. **Workers & Pages → Create → Pages → Upload assets** is NOT what we want —
   choose **Connect to Git** instead, pick `westjw/govtech-dock`.
2. Build command: `python3 scripts/build_site.py` · output directory: `public`.
3. Name the project (e.g. `solesource`). First deploy runs on its own.
4. **Custom domains** tab → add the domain you bought. Cloudflare wires DNS
   itself since it is the registrar.

## 3a. Anyone can sign in, with the site's own sign-in (2026-11-13)

The owner: "we need a better landing page, accessing the job, company, and
conference boards should be sign in" (2026-10-22), then on 2026-11-13
"anyone can sign in" and "build".

**Why not Cloudflare Access for members.** Every person who signs in through
Access takes a Zero Trust seat until they go inactive; the free plan has 50,
and once they are used the next person is turned away ("Seat management" in
Cloudflare's docs). So members sign in with the site's own sign-in, and Access
keeps `/admin` for you and the admins you list: a handful of seats.

**What is built (in code):**
- `/` with no sign-in is `landing.html`; every board page, data file and
  endpoint needs a sign-in (`functions/_gate.js`). Unchanged.
- **The site's own sign-in**, `functions/signin/` and `functions/_session.js`:
  - `/signin`: Continue with Google (when `GOOGLE` is true), or an email
    address. The email carries a link (opening it shows "Sign in as <your
    address>" and one button, so a company mail scanner that opens every link
    signs nobody in) and a 10-character code (signs in the device that
    asked). Both work 15 minutes.
  - Google is Google's own OAuth with our client (code flow with PKCE,
    asking only `openid email`), not an Access application.
  - A sign-in is a cookie (`__Host-sj_session`, 30 days, HttpOnly, Secure)
    sealed with `SESSION_SECRET`. Nothing is stored: no accounts, no
    passwords, no table. Changing `SESSION_SECRET` signs everybody out.
  - Email sign-ins share the free Resend allowance (100 a day) with the alert
    digests, so they are capped: 20 a day per network (an IPv6 /48), 4 per
    inbox (`+tags` and Gmail dots count as one), 60 in all
    (`SIGNIN_MAILS_PER_DAY` overrides the 60; step 8). A refused request writes
    nothing to KV.
  - **A bot check on the email, built and OFF** (2026-12-14, your 12-11
    answer: "add Cloudflare Turnstile (free) to sign-in"):
    `functions/_turnstile.js`. It switches on only when BOTH
    `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET` are set (step 7); with
    either missing the sign-in is exactly what it was. On, the email form
    shows Cloudflare's widget, and no email is sent until Cloudflare confirms
    a person pressed the button: no check, a failed one, or Cloudflare not
    answering, and the page says so and sends nothing. Google costs no email. Resend's click and open tracking
    are OFF on sledjobs.com (checked 2026-11-13); keep them off, or every
    sign-in link would pass through Resend's redirector.
- **`/admin` reads Access alone.** The site's own sign-in never opens it, not
  even on your address; it still needs owner or admin on the Users board.
  An Access sign-in also opens the boards, so you need one sign-in, not two.
- The Job Hunter beta page moved to `/beta/` (`/admin/hunter/` forwards),
  and the account menu asks `/api/whoami`, both outside `/admin`.

**Your steps, in this order (about 10 minutes):**
1. **Fail closed** stays on (§3 step 1).
2. **The session secret.** In Terminal run
   `openssl rand -base64 48 | tr -d '\n' | pbcopy` (it copies a random
   secret; nobody sees it). Then Workers & Pages → `solesource` → Settings →
   Variables and secrets → **Add** → Type **Secret**, name `SESSION_SECRET`,
   paste, Save, for **Production**. Never rename a secret in place: delete
   and add again (§3b's lesson).
3. **Google (optional today; email works without it).** Google Cloud console
   → APIs & Services → Credentials → Create credentials → **OAuth client
   ID** → Web application, name `SLED JOBS sign-in`. Authorized redirect URI:
   `https://sledjobs.com/signin/google/callback` (only that one). Copy the
   client ID and secret into two more Pages secrets, `GOOGLE_CLIENT_ID` and
   `GOOGLE_CLIENT_SECRET`. On the OAuth consent screen the app needs only the
   `openid` and `email` scopes and must be **In production**, not Testing
   (Testing admits only listed test users).
4. **A new deployment** so the Functions see the secrets: Deployments → the
   latest → Retry deployment (or let the next push do it).
5. **Access back to `/admin`.** Zero Trust → Access controls → Applications
   → the EXISTING application → Edit → put the **Path** `admin` back on all
   three hostnames (`sledjobs.com`, `www.sledjobs.com`, `solesourcejobs.com`).
   **Leave its policy as it is** (you and your admins), not Everyone. Cookie
   Path Attribute stays OFF, so your Access sign-in counts on the boards too.
   No new application, and no `*.sledjobs.com` wildcard. (The "SLED JOBS
   Google sign-in" Access application the old §3d described is NOT needed.)

6. **Optional, recommended once strangers arrive:** Security → WAF → Rate
   limiting rules. The Free plan allows ONE rule, matching on the path only,
   counting per IP over 10 seconds. Set: URI Path equals `/signin/email`, OR
   URI Path equals `/signin/code` (both take only POSTs that matter, so no
   method is needed); more than 3 requests in 10 seconds; Block for 10
   seconds. It refuses a script at the edge before any Function runs, so it
   costs neither a request nor a KV write. It is per IP, so it slows one
   person and not a crowd: the day's 60 sign-in emails can still be spent by
   someone with many networks (the shared count is approximate across
   Cloudflare's locations), after which email sign-in waits for midnight UTC
   and Resend's own 100 a day is untouched past that. Google sign-in is the
   way in no allowance limits. A firm count would need a Durable Object, a
   small separate Worker; not worth it until abuse is seen.

7. **The bot check (Turnstile, free, ~10 minutes).**
   - Cloudflare dashboard → your account → **Turnstile** (left sidebar; type
     "Turnstile" in the dashboard search if it has moved) → **Add widget**.
     Name `SLED JOBS sign-in`. Hostnames: `sledjobs.com` only (not
     `localhost`, not the pages.dev alias). Widget mode **Managed**.
     Pre-clearance **No**. Create.
   - Copy the **Site Key** into Workers & Pages → `solesource` → Settings →
     Variables and secrets → **Add** → Type **Text**, name
     `TURNSTILE_SITE_KEY`, for **Production**. (It is printed into the page,
     so it is not a secret.)
   - Copy the **Secret Key** into another **Add** → Type **Secret**, name
     `TURNSTILE_SECRET`, for **Production**. Paste it nowhere else.
   - Leave both off **Preview**: a preview's address is not on the widget's
     hostname list, so every sign-in there would be refused.
   - A new deployment (step 4), then **you, in a private window**: open
     `https://sledjobs.com/signin`, wait for the widget to say it is done,
     ask for the email, and sign in. If the widget shows an error or the
     email never comes, delete `TURNSTILE_SECRET` and redeploy: the sign-in
     goes back to exactly what it was while you look.
   - The check needs JavaScript; a visitor with it switched off cannot sign
     in by email once this is on, and the page tells them why.

8. **More sign-in emails a day (once the account is on Workers Paid).**
   - Resend → Settings → Billing → upgrade to **Pro** (about $20 a month,
     50,000 emails a month, no daily limit). Every app on that Resend
     account shares the 50,000.
   - Then Workers & Pages → `solesource` → Settings → Variables and secrets →
     **Add** → Type **Text**, name `SIGNIN_MAILS_PER_DAY`, value **500**, for
     **Production**, and a new deployment. 500 a day at most is 15,000 a
     month, under a third of Pro's, so the alert digests keep the rest.
   - Only after the Workers Paid switch: every sign-in email spends three KV
     writes, and the free plan has 1,000 a day for sign-ins, alerts, claims
     and ratings together, so 500 would empty them on a busy day. Until
     then leave it unset (60).

**Check it afterwards** (Claude can run the curls). The two `403`s are
true until §5 (launch); after the flip both are `200`, and a door that
keeps its sign-in, such as `"https://sledjobs.com/claim?co=axon"`, answers
`403` with the sign-in card instead:
- `curl -sI https://sledjobs.com/` → `200`, no `location:` to cloudflareaccess.com
- `curl -sI "https://sledjobs.com/?tab=jobs"` → `403` (the sign-in card)
  until §5 (launch); `200` after
- `curl -sI https://sledjobs.com/data/board.json` → `403` until §5
  (launch); `200` after
- `curl -s -o /dev/null -w '%{http_code}\n' https://sledjobs.com/signin` →
  `200` (`503` means `SESSION_SECRET` is not seen yet: step 2 or 4)
- **You, in a private window:** open `https://sledjobs.com/?tab=jobs`, sign
  in by email, and the jobs board must load (after §5 the board loads
  signed out: start at `https://sledjobs.com/signin` instead). Then the
  same with Google once step 3 is done, after which `GOOGLE` in
  `functions/_gate.js` goes to true.
- `https://sledjobs.com/admin/` from that private window → Access's own
  sign-in, never the queues.

**Taking someone's admin away** is the Users board plus a deploy, or the
Access policy, whichever is sooner. Taking a member's sign-in away is not
possible one person at a time; changing `SESSION_SECRET` signs everybody out.

## 3e. Saved roles follow the sign-in (2026-11-18, ~3 minutes)

The owner: "saves should follow my sign-in". The code is in
`functions/api/saved.js`; it needs one database, and until it has one the
board keeps saved roles in each browser exactly as before (it answers 501
not_configured, and the board falls back). Why D1 and not the ALERTS KV is in
CLAUDE.md ("Saved roles follow the sign-in"): KV's free 1,000 writes a day are
the sign-in's.

**Your steps:**
1. Cloudflare → **Storage & databases → D1 SQL database → Create**. Name it
   `sledjobs`, leave the location on automatic, **Create**. Nothing else: the
   endpoint makes its own tables on first use.
2. **Workers & Pages → `solesource` → Settings → Bindings → Add → D1
   database.** Variable name **`DB`** (exactly), database **`sledjobs`**,
   **Save** (Production).
3. A new deployment, so the Functions see the binding (Claude can push an
   empty commit, or Deployments → latest → Retry deployment).

**Check it afterwards:** signed in, open the Saved tab: it says "These follow
your sign-in". Save a role, then open the board signed in on another browser
(a private window will do): the role is there. On a shared browser,
whoever signs in after you never sees your list: it is set aside for you
until you sign in there again. The list itself stays with the sign-in.

## 3h. The private backup on your Mac (2026-12-14, ~10 minutes)

Your answer: "Your Mac (nightly export, never in the public repo)".
`scripts/backup_private.py` copies the alert subscriptions and claims (the
ALERTS KV namespace) and the saved roles (the `sledjobs` D1 database) onto
this Mac every night. KV has no undo. D1's Time Travel goes back 30 days on
Workers Paid (7 on Free) and rolls back the whole database. This copy
outlives both.

**Where it goes:** `~/Library/Application Support/sledjobs-private-backup/`,
one folder a night, named by date. Folders are 700, files 600, and it keeps
the last 14 nights. It does not use `~/Documents`, because iCloud's "Desktop &
Documents" syncs that folder on this Mac, so a copy there would leave the Mac
(Job Hunter's backups moved out of it for the same reason). Time Machine, if
it is on, copies Application Support to a disk you hold. The script refuses
any folder inside a git repository or a synced folder, and `.gitignore`
ignores its files as a second lock.

**What it never does:** print a record (its log has counts only), write
anything when a read fails (it exits non-zero, keeps the last good nights and
says why), or hold a token that can write.

**If the records fall.** A read that works can still find an emptied
namespace. Each night is checked by WHICH records it holds, not how many:
subscriptions, their address index, claims, the claims each company holds,
saved roles and the people who saved them, each on its own. Only lasting
records count: an unconfirmed sign-up lapses after a week and an unconfirmed
claim after 30 days, by design, so neither is ever a loss (once confirmed,
they count). Tonight has fallen when it is missing at least 3 of one kind and
at least a quarter of what the night it is compared with held of that kind
(saved roles: at least 10 and half, since people unsave all the time). Its
log then says WARNING with the counts, the run exits 4, and that night is
kept past the 14. New sign-ups never make up for missing ones.

**What is compared.** With nothing kept, tonight against the newest night
before it. While a night is kept for a fall, tonight against:
- **each kept night**: the first one by all of its records, so a further
  loss on a later night is still measured from the night before the first,
  and a wipe in two steps keeps the night before the first step; a later one
  by the records the earlier ones do not hold;
- **the newest night before tonight**, counting only the records no kept
  night holds: people who signed up or saved roles after the fall. If
  tonight is missing at least 10 and half of one kind of those (so a few
  unsubscribes among a handful of new sign-ups are not a second fall), that
  night is kept as well, and the WARNING names each kept night and what it
  holds that tonight lacks.

A kept night is let go when a night holds three quarters of those records
again, in every kind. An earlier one stays as long as a later one does, since
the later one is counted against it. Until then the log says so every night.
If something was lost, restore from each night a WARNING names (RESTORE,
below). If the fall is real (you cleared out test sign-ups, say), say so
once, by hand:
```
python3 ~/govtech-dock-backup/scripts/backup_private.py --accept-fall
```
That run's night becomes the one the next are measured against, and every
night it was keeping is pruned like any other. A second run on the same day
(by hand after the nightly one, say) is checked the same way against the copy
it would replace: if it is missing that copy's records, the copy stays whole,
nothing is written or pruned, and it exits 4 with a WARNING; `--accept-fall`
replaces it. What this does not catch: a
loss spread over many nights, each one below those thresholds, so after a few
weeks of that no night in the 14 may hold the records, and only Time
Machine, if it is on, reaches further back. Nor does it catch a second wipe,
while a night is kept for a fall, of fewer than 10 records made since that
fall.

**Your steps:**
1. **Its own copy of the code**, which nothing else edits:
   ```
   git -C ~/govtech-dock fetch origin
   git -C ~/govtech-dock worktree add --detach ~/govtech-dock-backup origin/main
   ```
2. **A read-only API token.** Cloudflare → your profile icon → **My Profile →
   API Tokens → Create Token → Create Custom Token**. Name it
   `sledjobs-private-backup`. Give it exactly two permission rows and nothing
   else:
   - **Account · Workers KV Storage · Read**
   - **Account · D1 · Read**

   Account Resources: **Include · your account** (this one only). Leave Client
   IP Address Filtering empty. TTL: no end date, or one a year out with a
   reminder in your calendar (an expired token stops the backup, and only its
   log says so). **Continue to summary → Create Token**, then **Copy** (it is
   shown once).
3. **Save it from the clipboard**, so it is never typed or shown:
   ```
   python3 ~/govtech-dock-backup/scripts/backup_private.py --save-token
   ```
   It writes `~/.config/sledjobs/cf_backup_token`, readable by you alone.
   Then copy something else, so the clipboard no longer holds the token.
4. **The three ids** (none of them secret) in `~/.config/sledjobs/cf_backup.json`:
   - the account id: **Workers & Pages** → the Account ID in the right-hand column;
   - the KV namespace id: **Storage & databases → Workers KV** → the namespace
     the `solesource` project binds as `ALERTS` (Workers & Pages → `solesource`
     → Settings → Bindings names it) → its ID;
   - the D1 database id: **Storage & databases → D1 SQL database → `sledjobs`**
     → its Database ID.
   ```
   cat > ~/.config/sledjobs/cf_backup.json <<'EOF'
   {"account_id": "PASTE", "kv_namespace_id": "PASTE", "d1_database_id": "PASTE"}
   EOF
   ```
5. **Check it** (reads one page of keys and the table list; writes nothing):
   ```
   python3 ~/govtech-dock-backup/scripts/backup_private.py --check
   ```
   Two lines, "KV: the token can read..." and "D1: the token can read...". If
   the D1 line is a refusal (HTTP 403) while KV reads, see "If the D1 read is
   refused" below.
6. **The nightly job** (03:30 on this Mac's clock; a Mac asleep then runs it
   when it wakes):
   ```
   sed -e "s#__HOME__#$HOME#g" -e "s#__PYTHON__#$(command -v python3)#g" \
     ~/govtech-dock-backup/deploy/launchd/com.sledjobs.backup.plist \
     > ~/Library/LaunchAgents/com.sledjobs.backup.plist
   launchctl load ~/Library/LaunchAgents/com.sledjobs.backup.plist
   launchctl start com.sledjobs.backup
   tail ~/Library/Logs/sledjobs-backup.log
   ```
   The log's last lines name tonight's folder and count the records. `python3`
   must be the one that has `requests` (the Workday job uses the same one).

Update it later: `git -C ~/govtech-dock-backup fetch origin && git -C
~/govtech-dock-backup checkout --detach origin/main`. Stop it: `launchctl
unload ~/Library/LaunchAgents/com.sledjobs.backup.plist`.

**If the D1 read is refused.** The only way to read D1 rows over the API is
its query endpoint. Whether a token with D1 **Read** alone may call it was not
tested: this Mac had no Cloudflare token when the script was written. If
`--check` reads KV and is refused on D1 with HTTP 403, change the token's D1
row to **Edit**. That token could then also write the database, so it is
your call. The KV row stays Read either way.

### RESTORE

The backup's token cannot write, by design. Restoring is done with wrangler,
signed in as you (`npx wrangler login` opens the browser). Pick the newest
night from BEFORE the loss:
`ls ~/Library/Application\ Support/sledjobs-private-backup/`.

**Build the kit first** (it reads the night and writes two files beside it,
600, in the night's `restore/` folder; it calls nothing):
```
python3 ~/govtech-dock-backup/scripts/backup_private.py \
  --restore-kit ~/Library/Application\ Support/sledjobs-private-backup/2026-12-20
```
It prints how many records and rows it will put back, and the two commands
below with your namespace id filled in. `restore-kv.private.json` is the
night's records minus any whose expiry has passed (Cloudflare refuses a past
expiry, and one refusal fails the whole write). `--prefix sub --prefix em`
puts back subscriptions only. Always restore those two together: `em:` is how
a sign-up finds its subscription.

**When the WARNING names two nights** (records lost, then the ones that came
after them lost too: the earlier night holds the first, the later night the
second), build a kit from each and put both back. The KV files go in oldest
night first, since a write replaces a record of the same name and the newer
copy should land last. The D1 files go in newest night first, since they
never overwrite a row and the newer row should go in first.

**Subscriptions and claims (KV):**
```
npx wrangler kv bulk put --remote --namespace-id <kv_namespace_id> \
  ~/Library/Application\ Support/sledjobs-private-backup/2026-12-20/restore/restore-kv.private.json
```
Read this before you run it:
- **A KV write replaces a record of the same name.** Restore after a loss, not
  to undo one person's change: a subscription written back over a live one
  sets its `last_sent` back, and that person's next digest repeats a window.
- **Anyone who stopped their alerts after that night comes back.** Stop deletes
  the record and nothing keeps a list of who left (on purpose: see CLAUDE.md,
  "Unsubscribe deletes"). If you know of a stop since that night, delete that
  record again after the restore: the kit file names it by address, and
  `npx wrangler kv key delete --remote --namespace-id <id> "sub:<its token>"`
  removes it. Delete its `em:` record the same way.
- Confirmed claims come back confirmed. The nightly `sync_claims.py` reads them
  again; there is nothing else to do.

**Saved roles (D1):**
- **Within Time Travel's window** (30 days on Workers Paid, 7 on Free), the
  whole database as it was at a minute you name:
  ```
  npx wrangler d1 time-travel info sledjobs --timestamp 2026-12-20T03:00:00Z
  npx wrangler d1 time-travel restore sledjobs --timestamp 2026-12-20T03:00:00Z
  ```
  This replaces EVERYTHING in the database with that minute's copy, sign-in
  tables included, and anything saved since is gone. The restore prints a
  bookmark for the state it replaced. Keep it: `npx wrangler d1 time-travel
  restore sledjobs --bookmark <it>` undoes the restore.
- **Older than that, or to put back missing rows without rolling anything back:**
  ```
  npx wrangler d1 execute sledjobs --remote \
    --file ~/Library/Application\ Support/sledjobs-private-backup/2026-12-20/restore/restore-d1.private.sql
  ```
  It makes the tables if they are missing and puts back rows that are not
  there. It leaves every existing row alone, since a row there now is newer
  than the backup. It also moves each person's version on, so a board that is
  open reads again before it writes.

## 3f. Job Hunter signs in with SLED JOBS (design C, 2026-11-23, ~25 minutes)

Your pick of three: "C: B plus popout". Access stays in front of Job Hunter
and its only button becomes **Sign in with SLED JOBS**; signed in on the board
already, you go straight through. The board's own server asks Job Hunter for
a role's panel with a service token, so the panel never asks you to sign in.
Job Hunter stays a closed beta: the Users board's `hunter` role (or `owner`)
gets a sign-in, everybody else is told it is a closed beta, and the "Beta
users" policy stays as the second lock on the sign-in. (Not on the panel:
the board's server reaches Job Hunter on the service token, so there the
second lock is Job Hunter's own link of the address to an account.) How it
works is in CLAUDE.md ("Job Hunter signs in with SLED JOBS"). Two rules hold
throughout: **never a new Access application** (the existing "Job Hunter
beta" is the one you change) and **no `*.sledjobs.com` wildcard**.

**Before you start:** the board's D1 database is bound as `DB` (§3e; the
one-time codes live there) and `SESSION_SECRET` is set (§3a).

**First, BEFORE step 2 adds the `SLED JOBS` identity provider** (review,
2026-11-24): identity providers belong to the whole Zero Trust account, not
to one application, so these two come before it exists.
- **Every application's login methods.** Zero Trust → Access →
  Applications, and open every application listed, one at a time: at least
  "SLED JOBS admin", the `*.solesource-c6g.pages.dev` preview application
  and "Job Hunter beta". In each: Edit → **Login methods** (the
  Authentication tab on older screens) → turn **Accept all available
  identity providers** OFF, leave ticked the methods that application uses
  today (One-time PIN on "SLED JOBS admin"), and Save. Why: an application
  with that switch on offers every identity provider in the account, one
  added later included, without anything being ticked.
- **"SLED JOBS admin" requires the one-time PIN.** In that application, open
  every **Allow** policy → Edit → add a rule **Require** → **Login
  Methods** → `One-time PIN`, and Save. Why: Cloudflare's Login Methods
  selector checks which identity provider a person signed in with, so a
  sign-in through `SLED JOBS` is refused at /admin even if that application
  were ever to offer it.

**Your steps, in this order:**
1. **The key and the client secret.** Yourself, in the macOS **Terminal**
   app (not the Claude app's own terminal panel, which a Claude session can
   read), in the repository folder: `node scripts/jh_signin_secrets.mjs`.
   Claude never runs it and never needs to see what it prints; never paste
   its values into a chat. It prints three values ONCE, on that terminal
   only (into a file or a pipe it prints nothing), and saves nothing.
   Workers & Pages → `solesource` → Settings → Variables and
   secrets → **Add**, Type **Secret**, Production, one each:
   `OIDC_SIGNING_JWK`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`. Keep the
   client id and secret on screen for step 2, then close the Terminal tab.
   A new deployment (Deployments → latest → Retry deployment). Check:
   `curl -s https://sledjobs.com/oidc/jwks` shows one key with no `"d"` in
   it, and `curl -s https://sledjobs.com/.well-known/openid-configuration`
   names the issuer `https://sledjobs.com`.
2. **The identity provider.** Zero Trust → Integrations → Identity providers
   → **Add new** → **OpenID Connect**. Name `SLED JOBS`. App ID: the
   `OIDC_CLIENT_ID`. Client secret: the `OIDC_CLIENT_SECRET`. Auth URL
   `https://sledjobs.com/oidc/authorize`, Token URL
   `https://sledjobs.com/oidc/token`, Certificate URL
   `https://sledjobs.com/oidc/jwks`. **PKCE on.** Scopes `openid email`;
   email claim `email`. Save, then **Test**: you meet the board's sign-in (or
   go straight through if signed in there), and Access shows your address.
   An address without the `hunter` or `owner` role sees "Job Hunter is in a
   closed beta" instead, which is right.
3. **Job Hunter's application.** Access → Applications → the EXISTING "Job
   Hunter beta" → Edit → **Login methods**: Accept all available identity
   providers still OFF, tick **only** `SLED JOBS`, and turn **Instant
   Auth** on. Keep the "Beta users" policy as it is. Then open every other
   application once more and make sure `SLED JOBS` is ticked on none of
   them, "SLED JOBS admin" above all. Why: `SLED JOBS` is Job Hunter's
   sign-in alone, and on any other application the board's own 30-day
   sign-in, which cannot be taken back one person at a time, would open it.
4. **The popout's service token.** Access → Service credentials → Service
   Tokens → **Create**, name `board popout`. Copy its Client ID and Client
   Secret (the secret is shown once). On "Job Hunter beta", add a policy:
   Action **Service Auth**, Include → Service Token → `board popout`. Then
   two more Pages secrets: `JH_SERVICE_TOKEN_ID` (the Client ID) and
   `JH_SERVICE_TOKEN_SECRET` (the Client Secret), and a new deployment. In
   Job Hunter's serve plist put the Client ID (only the ID) as
   `JH_BOARD_SERVICE_TOKEN` and restart Job Hunter's server (Job Hunter's
   deploy/README.md says how). The token passes Access on every path of
   hunter.sledjobs.com, so Job Hunter believes it only together with the
   board's signed assertion, and only for the panel's one route.
5. **Who is in the beta**: grant `hunter` on the Users board, as today, and
   keep each person on "Beta users".

**Check it afterwards** (Claude can run the first two):
- `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://sledjobs.com/oidc/token`
  → `400` (a JSON error, not the board's sign-in card: the door is open to
  Access). `503` means a secret from step 1 is missing or the deploy has not
  happened. The door counts only requests that are not its one client:
  twenty of those an hour from one network are answered `invalid_client`,
  and past them `429`. Access, which holds the client secret, is never
  counted and never refused, whatever address it calls from (Cloudflare's
  own Workers share one).
- `curl -s https://sledjobs.com/oidc/jwks` → `{"keys":[{"kty":"EC",...}]}`.
- **You, in a private window:** `https://hunter.sledjobs.com/` → the board's
  sign-in, by email → Job Hunter. Then, signed in on the board, open Job
  Hunter again: no sign-in at all.
- **And in a private window:** `https://sledjobs.com/admin/` → Access's own
  page asking for your email for a one-time PIN, with no `SLED JOBS` button
  on it.
- **The panel:** on any role on the board, **Job Hunter ▸** fills in with no
  sign-in. If it says something else instead, each answer says where to
  look:
  - "The board's way in to Job Hunter is not set up yet": the board's side,
    step 4's Pages secrets (or the D1 binding of §3e), or step 1's
    `OIDC_SIGNING_JWK`, missing or badly pasted (then
    `curl -s https://sledjobs.com/oidc/jwks` answers `503` too).
  - "Job Hunter did not let the board in": Job Hunter's side. Its
    `JH_BOARD_SERVICE_TOKEN` is missing from the serve plist (or the server
    was not restarted after it was set), or it is not the `board popout`
    token's Client ID, or Job Hunter could not check the board's signature.
    Its serve log says which, in a line starting `board-role:` (a missing
    variable logs nothing).
  - "did not answer": Job Hunter is asleep or offline, or Access did not let
    the token through (step 4's Service Auth policy on "Job Hunter beta", or
    a `JH_SERVICE_TOKEN_ID` / `JH_SERVICE_TOKEN_SECRET` that is not the
    token's).
  - "no Job Hunter account is linked to that address": everything works, and
    the address you signed in with opens no account in Job Hunter.
  - "Wait a minute": that sign-in asked about more than twenty roles in a
    minute. The board holds each person to that, so one script cannot swamp
    Job Hunter.

**A new signing key, once a year (a routine rotation).** Pages never shows a
secret again, so the key in use cannot be copied, and is not needed: its
public half is what `/oidc/jwks` prints.
1. `curl -s https://sledjobs.com/oidc/jwks` and copy what it prints, whole.
   It should hold ONE key; two means the last rotation's
   `OIDC_SIGNING_JWK_OLD` is still set: delete it, redeploy, start again.
2. Add a Pages secret `OIDC_SIGNING_JWK_OLD` and paste that in.
3. In the macOS Terminal app, `node scripts/jh_signin_secrets.mjs --key`, and
   replace `OIDC_SIGNING_JWK` with the key it prints. A new deployment.
4. Check: `curl -s https://sledjobs.com/oidc/jwks` shows two keys, the new
   one first. Both are published, so nothing signed a minute ago fails.
5. A day later, delete `OIDC_SIGNING_JWK_OLD` and redeploy.

**If the signing key may have leaked** (pasted somewhere, shown to someone,
or the Pages secrets exposed), it must stop being trusted at once, so this
is NOT the routine rotation: the old key is never published again.
1. Set no `OIDC_SIGNING_JWK_OLD`; delete it if it is there.
2. In the macOS Terminal app, `node scripts/jh_signin_secrets.mjs --key`;
   replace `OIDC_SIGNING_JWK` with what it prints, and a new deployment, at
   once. A sign-in under way in those minutes may fail once; trying again
   works.
3. The popout's service token sits in the same Pages secrets, and whoever
   holds it and the leaked key can ask Job Hunter's panel as anybody: give
   it a new secret in the same sitting, and end the old one AT ONCE.
   Access → Service credentials → Service Tokens → `board popout` →
   **Rotate secret**, and where it asks "Keep the current secret valid
   for", ALWAYS choose **Revoke immediately**. Never a grace period after a
   leak: for as long as one runs, the old secret still passes Access on
   every path of hunter.sledjobs.com. Disabling the token first (**Disable
   token**) is an extra step, not a replacement: the rotation still
   chooses Revoke immediately, since a token turned back on while a grace
   period runs could let the old secret in again. (While the token is
   disabled, the panel is off.) Put the new secret in the Pages secret
   `JH_SERVICE_TOKEN_SECRET`, and a new deployment; until it is live the
   panel says Job Hunter did not answer. If you disabled the token, turn it
   back on (**Enable token**) only once the rotation with Revoke immediately
   is done and the new secret is in `JH_SERVICE_TOKEN_SECRET` and deployed;
   then the panel check under **Check it afterwards** must pass (it cannot
   while the token is off). (A new token instead works too:
   delete the old one and create one as in step 4 above; a new token has a
   new Client ID, so `JH_SERVICE_TOKEN_ID`, the Service Auth policy and Job
   Hunter's `JH_BOARD_SERVICE_TOKEN` all take the new one.)
4. Check: `curl -s https://sledjobs.com/oidc/jwks` shows ONE key, and its
   `kid` is not the old one. Only then go on: before the new deployment is
   live, Job Hunter would read the old key again.
5. Restart Job Hunter's server (its deploy/README.md says how). It holds
   the board's keys from its last read and may go on believing the old one
   for a while after the new key is published; the restart makes it forget
   the old one at once.

If the Pages secrets as a whole were exposed, so was every one of them: a new
client secret (below) in the same sitting, and a new `SESSION_SECRET` (§3a
step 2; it signs everybody out).

**A new client secret**: in the macOS Terminal app,
`node scripts/jh_signin_secrets.mjs --secret` (not a plain run, which makes a
new key and a new client id too), and paste it into the Pages secret
`OIDC_CLIENT_SECRET` and the `SLED JOBS` identity provider's Client secret,
one straight after the other, then a new deployment. `OIDC_CLIENT_ID` and
`OIDC_SIGNING_JWK` stay as they are.

**A new secret for the service token, routinely** (nothing leaked): Access →
Service credentials → Service Tokens → `board popout` → **Rotate secret**
may keep the current secret valid for a short grace period (an hour is
plenty), so the panel keeps working while the new secret goes into
`JH_SERVICE_TOKEN_SECRET` and a new deployment. After a leak, never: Revoke
immediately, as above.

**Taking someone out of the beta**, in this order. The panel reaches Job
Hunter on the service token, never on the person's own Access sign-in, so
"Beta users" does not stop it, and an Access session already granted lasts
until it expires.
1. **In Job Hunter, unlink every address and revoke every token of
   theirs.** On the Mac, in Job Hunter's folder,
   `python3 scripts/accounts_cli.py --list` shows each token and each
   linked address beside their account's owner id (the `--owner` they
   were onboarded as). Unlink every address and revoke every token it
   shows for that owner id, each by the hash its line shows; for an
   address,
   `python3 scripts/accounts_cli.py --unlink-email <hash> --why "out of the beta"`
   (the address itself works too, but reaches only that one), and for a
   token,
   `python3 scripts/accounts_cli.py --revoke <hash> --why "out of the beta"`.
   Then `--list` once more: nothing may be left beside their owner id, for
   one address or token left behind still opens their account. This stops
   Job Hunter and the panel at once: Job Hunter maps the address, Access's
   or the one the board signs for the panel, to an account on every
   request, and an unlinked address opens none.
2. **At Access**: take their address off the "Beta users" policy, so they
   cannot sign in again, and end the session they already have: Zero Trust
   → Users → the person → **Revoke session**.
3. **On the Users board**: take `hunter` off them. That stops the board
   giving them a sign-in code for Job Hunter, or a panel, after the board's
   next nightly and deploy; until then their board sign-in (30 days, and
   not ended one person at a time) still asks, and step 1 is what makes Job
   Hunter say no.

Switching the panel off for everybody is deleting the `board popout` service
token (Zero Trust → Service Tokens): the panel then says Job Hunter did not
answer, and nothing else changes.

## 3g. Morning digests (2026-12-14, ~15 minutes, in this order)

The alerts promise "every weekday morning"; they arrived in the afternoon or
evening because GitHub starts the nightly hours late (your answer, 12-11:
"Send them in the morning"). `.github/workflows/digest.yml` sends them from
the board last night committed, woken at 06:30 New York time by a Cloudflare
Worker (`deploy/digest-cron/`). Until step 4, nothing changes: the nightly
sends as it always has and the morning job does a dry run.

**Your steps:**
0. **Before this goes on main: tag rulesets.** From its first night on main
   the nightly creates a tag, `digests/<date>`, before each weekday's
   digests. GitHub → the repository → Settings → Rules → Rulesets: if a
   ruleset there covers tags, let GitHub Actions create tags matching
   `digests/*` (or take `digests/*` out of what it covers). With no tag
   ruleset there is nothing to do. Skipped, nobody loses a digest before
   step 4 (the nightly sends anyway and opens an issue, "The alert digests
   need a look", every weekday until it is fixed); after step 4 no digest
   goes out at all, because nobody can claim the day.
1. Once this is on main, nothing changes for subscribers: the nightly sends
   as it always has. What is new is the tag: each weekday the nightly first
   creates `digests/<date>` (GitHub → Code → Tags lists them), which is how a
   day's digests are sent once and only once. Leave them; they commit nothing
   and build nothing.
2. Make the GitHub token and deploy the Worker: `deploy/digest-cron/README.md`,
   steps 1 and 2.
3. On the next weekday, check GitHub → Actions → **morning-digests**: a run
   at about 06:31 New York time, started by workflow_dispatch, listing who
   would be mailed (a dry run). If none came, the Worker's Logs say why.
4. **Hand sending to the morning.** GitHub → the repository → Settings →
   Secrets and variables → Actions → **Variables** tab → New repository
   variable: name `MORNING_DIGESTS`, value `1`. **Any time except 06:30 to
   09:00 New York time on a weekday** (an evening is simplest). Whichever job
   sends on a day claims it first (the tag `digests/<date>`), so nobody is
   mailed twice, and from 09:00, once the morning window has passed, the
   nightly stands in for a weekday the morning has not sent. Flipped between
   06:30 and 09:00, the morning may already have done its dry runs and the
   nightly, if GitHub reaches its send step before 09:00, does one too:
   nobody is mailed that day. Expect one weekday with no digest for daily
   subscribers: the evening digest carried that night's roles, and the next
   one is the following morning's. Flipped after 09:00 but before that day's
   nightly sends, the nightly sends that day's digests itself (the roles
   through the night before), and its run (Actions → **daily-refresh**) says
   so in one notice, on its "Send alert digests" step, with the same line in
   the run's summary: this morning's digest.yml run was a dry run because
   `MORNING_DIGESTS` was not yet 1 when it ran, and "the switch was turned on
   after this morning's run; nothing is wrong". No warning, and no issue. If
   the run shows two warnings instead, one on "Send alert digests" ("No
   morning run claimed ...") and one on the step after it ("no morning run
   sent the day's alert digests, so the nightly did ..."), and opens the
   issue "The alert digests need a look", open that morning's run under
   Actions → **morning-digests**. If it failed or never ran, the issue is
   real: from tomorrow that job sends, so find out why (its log, or the
   Worker: `deploy/digest-cron/README.md`). If it succeeded, GitHub
   could not list it to the nightly (the first warning then ends "GitHub
   could not say whether this morning's runs were dry runs"); that day it
   means nothing, so close the issue.

**To hand it back to the nightly:** delete the variable, or set it to
anything but `1`. Do it in the evening, after that day's nightly has run, or
at the weekend: on a weekday the morning has already sent, a nightly that
cannot settle the day's claim with GitHub after three tries sends anyway once
the switch is off, so on a rare day a second digest can go out. **If
morning-digests goes red:** "sent by the fallback schedule" means the mail
went out late and the Worker did not ask GitHub that morning (its token
expires: README step 1 again); "COULD NOT CLAIM" means nothing was sent, and
those roles go out in the next digest; "could not be read" or "could not be
recorded" is Cloudflare KV, read below. **The
nightly never goes red over the digests' claim, or over Cloudflare KV** (the
role review runs only after a nightly that succeeded): it says so in a
warning and in one issue assigned to you, "The alert digests need a look".
"The nightly did" there means the morning sent nothing that day and the
nightly sent last night's roles instead (the Worker again); "sent them
anyway" means the day could not be claimed before the morning was live (a
tag ruleset: step 0); "sent nothing" means it could not tell whether a
morning run had. **Cloudflare KV, in either job:** "subscription(s) could
not be read" means those people (or, when it is "the list of alert
subscriptions", everybody) got no digest that day and get their roles in
their next one: nothing to do unless it happens again, and then check the
`CF_API_TOKEN` secret or Cloudflare's status. "WERE SENT MAIL that could not
be recorded" means those people have the digest but its `last_sent` was not
written, so their next digest may repeat it: re-running does NOT fix it (it
would send again); advance `last_sent` in KV by hand (the issue names each
by the first characters of its KV key), or accept the repeat. Close the
issue when you have looked. Never re-run refresh.yml to send a digest: it
re-runs the whole night.

## 3. Signed-in only until launch (decided 2026-10-05)
**Read §3a first. Since 2026-11-13 Access covers `/admin` ONLY, for good.**
Steps 3 to 5 and the Verify below are the 2026-10-05 history, when Access
covered whole hostnames and was how everyone signed in. Do NOT clear the Path
now: Access would answer every request at the edge with a policy that admits
only you and your admins, and every member, the landing page, `/signin` and
every alert's "Stop these emails" link would meet Access instead. Step 1,
Fail closed, still holds.

The whole site stays private until it is ready to go live. Two doors guard it,
and both check a sign-in from the SAME Access application, the one that
already guards `/admin`. So there is no new secret, variable or application.

**The code door: `functions/_gate.js`. Done in code.** It runs first in
`functions/_middleware.js` on every request and every hostname, including
`solesource-c6g.pages.dev`, which Access does not cover (§1c). It only works
while the Function runs: see step 1 below.
- A visitor without a verified sign-in gets a short holding page ("SLED JOBS
  opens soon", with a Sign in link). An endpoint refuses with JSON 403.
- Only `/admin/api/login` and `/admin/api/whoami` stay open, the same two the
  `/admin` door leaves open - plus a mail client's one-click unsubscribe
  (a form POST to `/api/alerts?t=`), because digests keep going out while the
  site is private. That exception only matters while Access covers just
  `/admin`: after step 3 below, Access answers first and the one-click button
  in mail clients cannot work until launch (a second Access application with
  a Bypass would fix it; not worth it for one subscriber).
- `check_the_site_is_signed_in_only_until_launch` in `scripts/selftest.py`
  drives it through `scripts/gate_harness.mjs`.

**Your ~3 minutes in the dashboard. Step 1 is required.**
1. **Fail closed.** dash.cloudflare.com → **Workers & Pages** → `solesource` →
   **Settings** → **Runtime** → **Fail open / closed** → **Fail closed**. Save.
   - Why: this account is on the Workers Free plan, which allows 100,000
     Functions requests a day. Once that is spent, a project left on "Fail
     open" serves every static file without running any Function. That means
     no gate and no `/admin` door, including `/admin/users.json`, until
     midnight UTC.
   - Refused requests count toward the allowance, so anyone can spend it on
     purpose against the pages.dev alias. Found in review, 2026-10-05. The
     `/admin` door has had the same exposure since 2026-09-25.
   - The cost: if the allowance is spent, everyone, you included, gets a
     Cloudflare error page until midnight UTC. Workers Paid removes the daily
     limit, and with it the need for this setting.
   - curl cannot see this setting, so check it in the dashboard.
2. dash.cloudflare.com → **Zero Trust** → **Access controls** → **Applications**.
   Open the EXISTING application, the one whose hostnames are `sledjobs.com`,
   `www.sledjobs.com` and `solesourcejobs.com`, each with path `admin`.
   - **Do not create a new application.** The code accepts exactly one
     audience (AUD) tag (`functions/_access.js`), so two applications on the
     same hostnames cannot both work. If a second one gets created anyway,
     delete it and do step 3 on the original.
   - **No exceptions since 2026-11-13.** Google is the site's own sign-in
     now (§3a), so the `SLED JOBS Google sign-in` application the 2026-11-02
     plan allowed is not needed; if one was made, delete it.
   - Only if the original itself is gone: clear the Path on its replacement as
     in step 3, set the Pages variable `ACCESS_AUD` to the replacement's tag,
     and redeploy.
   - There is a SECOND, separate application, for `*.solesource-c6g.pages.dev`
     (measured 2026-10-05). It is what puts a sign-in in front of
     per-deployment and preview URLs. Leave it alone. Its sign-ins carry a
     different tag, so those URLs show the holding page even after you sign
     in. Use sledjobs.com.
3. **Edit** → under its public hostnames, clear the **Path** field (`admin`)
   on all three rows, so each one covers the whole hostname. Save.
   - Add no wildcard such as `*.sledjobs.com`. SLED HQ will live at
     `hq.sledjobs.com`, and its jobs feed must stay reachable for the
     nightly workflow.
4. Leave the policy as it is: your email, one-time PIN. Whoever that policy
   admits sees the whole site, so add an employee there and nowhere else.
5. In the application's settings, check that **Cookie Path Attribute** is OFF.
   If it is on, a sign-in at `/admin` does not carry to the
   rest of the site, and the holding page keeps asking you to sign in.

Steps 2 and 3 and the code deploy can come in either order. Until step 3,
the code door alone guards every hostname, and signing in goes through
`/admin`. That holds only with step 1 done. Until the code deploys, Access
guards the custom domains and the alias stays open. Do step 1 first, either
way.

**Verify, from any machine:**
```
curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" https://sledjobs.com/
curl -s -o /dev/null -w "%{http_code}\n" https://solesource-c6g.pages.dev/
curl -s -o /dev/null -w "%{http_code}\n" https://solesource-c6g.pages.dev/data/board.json
```
- The first should answer 302 to `solesource-c6g-pages.cloudflareaccess.com`,
  which is Access. A 403 means only the code door is up: the dashboard step
  is not done yet.
- The second and third should answer 403, which is the code door on the alias.
- In the dashboard, Settings → Runtime should show **Fail closed** (step 1).
- Then, in a browser, open sledjobs.com, enter the emailed code, and the
  board loads.

**What keeps running:** the nightly workflows, since none of them read the
live site. Alert digests also keep going: one subscriber, and its links work
once signed in.
**What stops:** search indexing, because every page answers with a sign-in,
and the public forms (alerts, add a company, claim).
**At launch: see §5.** Since 2026-12-11 launch is `BOARDS_OPEN = true`, not
`GATED = false` (owner: "Open the job and company pages, keep the landing
page as the front door"). Access stays on `/admin` throughout; its Path is
already `admin` and must never be cleared.
**Before that, enforce the content security policy** (added 2026-10-09). It
ships REPORTING: browsers run everything and print what they would block in
the console. While still signed in, open the board, a company page, a
conference page, /alerts and /claim on sledjobs.com with the browser's
console open, and search the console for "Content Security Policy". In
Chrome a report-only violation is an info line that reads "... violates the
following Content Security Policy directive ..." and ends "The policy is
report-only, so the violation has been logged but no further action has been
taken." (show the Info level, which the default filter may hide); in Firefox
it is a warning naming "Content-Security-Policy". Each one is something the
policy would break. If there are none, set `CSP_MODE = "enforce"` in
`functions/_csp.js` and push. selftest refuses `GATED = false` while the
policy only reports. In the Cloudflare dashboard, Rocket Loader must stay
off: it rewrites the page's scripts and their hashes stop matching.
**Done 2026-10-14: enforced.** The five pages were checked live while signed
in, and the console was not the instrument: the console readers available
to an agent do not see the browser's own policy messages. Each page's
loaded resources, inline-script hashes, handlers, `javascript:` urls and
images were checked against its own header, with a planted off-policy image
as the positive control. A `securitypolicyviolation` listener ran while the
board's seven tabs and a role were opened. Nothing would have been blocked.
Cloudflare's Web Analytics beacon (`static.cloudflareinsights.com`) is not
on the host list. It runs because the edge copies the response's nonce
onto it: a script carrying that nonce raised nothing, and a wrong one was
caught.

**Going private again** is §5's rollback: `BOARDS_OPEN = false`, push.

## 2b. solesourcejobs.com: redirected in code (2026-12-14); its mail is yours to lock

**The redirect (code, live on the next deploy).** Every request on
`solesourcejobs.com` or `www.solesourcejobs.com` that reaches the Pages
project gets a 301 (a 308 for a POST, so a mail client's one-click
unsubscribe stays a POST) to the same path and query on
`https://sledjobs.com`, before the gate runs, marked `no-store` so no
browser keeps it after the federal board takes the name. `movedHost()` in
`functions/_middleware.js`; held by
`check_the_site_is_signed_in_only_until_launch`. Two things answer before
the code and are left as they are:
- the zone's own redirect rule sends `www.solesourcejobs.com` to the apex
  first, so a www link takes two hops (www → apex → sledjobs.com), never a
  loop. For one hop, point that rule at `https://sledjobs.com` with the
  path and query kept, or delete it: Rules → Redirect Rules on the
  `solesourcejobs.com` zone.
- Access still answers `solesourcejobs.com/admin` itself (the existing
  application has that row). Sign in at `sledjobs.com/admin`. Do not edit
  the application for this, and never make a second one.
The `*.pages.dev` addresses are not redirected: they get `X-Robots-Tag:
noindex` instead, because the same suffix carries the per-deployment and
preview addresses, and a redirect would send every preview to production.

**Lock its mail (owner, about 3 minutes; DNS, so not something the code
can do).** Nothing sends from solesourcejobs.com since 2026-09-03 (§1b), so
say so to every receiving server, and nobody can send mail as it:
dash.cloudflare.com → the `solesourcejobs.com` zone → **DNS** → **Records**:
1. Look first. A name may carry only one SPF record, so an existing `TXT`
   starting `v=spf1` is edited to the value in step 2, not added beside.
   An `MX` record means mail to the old name still arrives somewhere:
   delete it unless that mailbox is still read. The old sending records
   (`resend._domainkey` and anything named `send`) go too, and the domain
   comes off Resend → **Domains**: a DKIM key left published would still
   pass DMARC for whoever holds it. Leave the Pages and Access records alone.
2. **Add record** → Type `TXT`, Name `@`, Content `v=spf1 -all`.
3. **Add record** → Type `TXT`, Name `_dmarc`, Content
   `v=DMARC1; p=reject; sp=reject; adkim=s; aspf=s`.
4. Optional, the "no mail here" record: Type `MX`, Name `@`, Mail server
   `.`, Priority `0`.
Verify: `dig +short TXT solesourcejobs.com` shows `"v=spf1 -all"` and
`dig +short TXT _dmarc.solesourcejobs.com` shows the `p=reject` line.
Take these off when the federal board takes the name: it will want its own.

**History: the www sign-in loop (OPEN 2026-09-03, moot since the redirect).**
Signing in at `www.solesourcejobs.com/admin` ends in ERR_TOO_MANY_REDIRECTS.
A redirect rule on that zone sends every www path to the apex, **including
Access's own callback**:

    curl -s -o /dev/null -w '%{http_code} %{redirect_url}' \
      'https://www.solesourcejobs.com/cdn-cgi/access/authorized?nonce=test'
    301 https://solesourcejobs.com/cdn-cgi/access/authorized?nonce=test

Access mints the nonce for the hostname the login STARTED on. Moving the
callback to a different hostname invalidates it, so Access begins again and
the browser loops. The other three hostnames answer 400 to that fake nonce,
which is correct: they process it themselves. `www.sledjobs.com` is fine
because it is a real Pages custom domain rather than a redirect.

**Fix (owner):** add `www.solesourcejobs.com` as a Pages custom domain on
`solesource`, the same as `www.sledjobs.com` — or exclude `/cdn-cgi/*` from
the redirect rule. Then clear cookies for the zone. **Until then, sign in at
`sledjobs.com/admin`.** Re-check with the curl above: anything other than a
301 means it is fixed.

## 3b. The "Add a company" form ~~(~3 min)~~ DONE, verified 2026-09-03
`GITHUB_SUBMIT_TOKEN` is a Pages secret on `solesource` and the form works:
a POST to `/api/submit` opened issue #12. **A Pages Function reads a new
variable only after the NEXT deployment** - saving the secret is not enough,
and the endpoint answered `not_configured` until a push redeployed. The
token is fine-grained, `westjw/govtech-dock` only, Issues read and write.
**Check its expiry before it lapses**; when it does, the form silently goes
back to the fallback link. The original instructions follow. The endpoint
(`functions/api/submit.js`) opens a GitHub issue and needs a token:
GitHub → Settings → Developer settings → Fine-grained tokens → one
repository (`westjw/govtech-dock`), permission **Issues: Read and write**
only. Then Cloudflare Pages → the project → Settings → Variables and
Secrets → add **encrypted** variable `GITHUB_SUBMIT_TOKEN`. Then push or
redeploy: a Function reads a new variable only after the next deployment
(measured 2026-09-03, above; an older line here said the opposite). Verify:
`curl -s -X POST https://sledjobs.com/api/submit -H 'content-type: application/json' -d '{"website":"https://example.com/"}'`
answers with an issue URL instead of `not_configured`. Until then the form's
fallback link opens the same issue template by hand, which works.

**The review that reads the company's own site (2026-12-14).** It runs in
`add-company.yml` only while the `ANTHROPIC_API_KEY` repository secret is
set (the nightly role review reads the same one), only on issues the form or
a maintainer opened (the form's issues are this token's, so they count as
yours), and at most 10 a day: about 2 cents each, 25 cents a day at most.
To turn this review alone off: `gh variable set ADD_COMPANY_REVIEW --body off`
(Settings > Secrets and variables > Actions > Variables). To turn it back
on: `gh variable delete ADD_COMPANY_REVIEW`. Never delete the secret for
this: the nightly would stop too. If this token is ever replaced by a
GitHub App's, every suggestion waits for a person until the workflow's gate
is taught the app's name. What a visitor writes in the note is never on
GitHub; read it with `python3 scripts/private_notes.py` (CLAUDE.md, "Add a
company").

## 3c. Log in, and who may reach what (nothing to set up)
Since 2026-11-13: members sign in at `/signin` (the site's own sign-in, §3a);
the account menu offers **Sign in** and, once in, **Sign out**. Access covers
`/admin` only, where `/admin/api/login` is your and your admins' sign-in.
Who may reach what is the owner's ruling on the desk admin's **Users** tab:
`admin` (the web admin, which also needs the Access sign-in) and `hunter`
(the closed Job Hunter beta page, `/beta/`). `data/users.json` carries a
handle, roles and a hash of the address, never the address; the build
refuses to ship a row with an `@` in it. Verify: signed out, `curl -s
https://sledjobs.com/api/whoami` answers `{"signed_in": false}`; signed in,
the account menu names your handle and shows the doors your roles open.

## 4. Deploying: already handled, and deliberately only one way

Cloudflare Pages is connected to the repository and builds on every push to
main. Its build command is `python3 scripts/build_site.py`, so the sanity
gate runs in the real deploy path: verified 2026-08-23 by feeding it a board
collapsed to 50 postings, which exits 1, fails the build, and leaves the
previous site up.

The workflow used to carry its own deploy step, gated on a variable. It is
gone. Two doors to production is worse than one, and the door that skips
silently when a variable is unset is the one nobody checks.

The CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID secrets are now unused by
any workflow. Nothing breaks if you leave them, but deleting them removes two
credentials that no longer do anything.

## 5. Going public: launch option C (~10 minutes, after the legal pages)

The owner's pick, 2026-12-11: "Open the job and company pages, keep the
landing page as the front door". It is ONE line: `BOARDS_OPEN` in
`functions/_gate.js`, committed `false`. `GATED` stays `true`: `false`
would be option B, every page and endpoint public, which was not picked.

**What opens when `BOARDS_OPEN = true`** (GET and HEAD, to anyone, no sign-in):
- the board at every address except the bare `/`: `/?tab=jobs`,
  `/?tab=companies`, `/?tab=conferences`, `/?role=<id>`. Jobs, companies and
  conferences are one app, so the conference board opens with the other two.
- the company pages `/c/<id>`, state pages `/s/<state>`, conference pages
  `/e/<conference>` and their `.ics`, `/cal/<sector>.ics`,
  `/conferences.ics` and `/feed.xml`;
- what the board draws from: `/data/board.json`, `/data/detail/<id>.json`,
  `/data/company-names.json`, the logos and the share cards;
- at build time, from the same line: the front page's tickers and its three
  board buttons open the board directly and its copy stops saying a board
  needs a sign-in; `robots.txt` and `sitemap.xml` offer the board, and keep
  crawlers off the doors below.

**What does not change:** a signed-out visitor at `/` (with or without
tracking parameters) still gets the arrivals-board landing page. A sign-in
is still required for job alerts (`/alerts` without a subscriber's own
link), `/claim`, saved roles (`/api/saved`), `/api/me`, ratings, Job Hunter
(`/beta/` and `/api/jh/*`) and every other `/api/` endpoint. `/admin` stays
behind Access and the admin door. A subscriber's `/alerts?t=` link and a
mail client's one-click unsubscribe work as they do today.
`check_launch_opens_the_boards_and_nothing_else` drives the gate with the
switch each way, and `check_the_build_follows_the_launch_switch` builds the
front page and crawl files each way, so the flip needs no test edit.

**In this order:**
1. **The legal pages are live** (privacy, terms, contact). Not before.
2. **Workers Paid, and keep Fail closed** (§3 step 1). Every request
   already runs the Function; opening the boards invites every visitor and
   every crawler to thousands of pages. On the free plan's 100,000 requests
   a day, a busy day or one crawl ends with everyone meeting a Cloudflare
   error page until midnight UTC. dash.cloudflare.com →
   **Workers & Pages** → **Plans** → **Workers Paid**. Leave **Settings →
   Runtime → Fail closed** as it is.
3. **More sign-in emails, now that Workers Paid is on: §3a step 8** (Resend
   Pro, then `SIGNIN_MAILS_PER_DAY` = `500` and a new deployment). Opening
   the boards brings the strangers who sign in; at the free 60 a day the
   email sign-in runs out first. Not before step 2: each sign-in email
   spends three KV writes, and only Workers Paid lifts the free 1,000 a day.
4. **The bot check, if it is not on yet: §3a step 7** (Turnstile, free),
   with its private-window sign-in. More emails a day is more for a script
   to spend; the check keeps them for people.
5. **Delete the stale deployments**, if they are still listed: Pages →
   `solesource` → **Deployments** → remove `eaffc723` and `5394c974`. They
   were built by a workaround that published the whole repo rather than the
   allowlisted `public/`, and each deployment keeps its own permanent hash URL.
6. ~~Make the repo public~~: done. The repo is public; nothing to do here.
   (That is also what switched on public submissions: the `add-company`
   issue template and its workflow need a repo the visitor can see.)
7. **selftest green on main**: the latest `selftest.yml` run on GitHub →
   Actions passed, or `python3 scripts/selftest.py` prints "all checks
   passed" (Pages deploys a push without running it).
8. **Flip the line**: in `functions/_gate.js` set
   `export const BOARDS_OPEN = true;`, commit, push to main, and wait for
   the Pages deploy (a minute or two).
9. **Verify, from any machine, signed out:**
   ```
   curl -s -o /dev/null -w "%{http_code}\n" "https://sledjobs.com/?tab=jobs"     # 200 (403 before)
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/c/axon           # 200
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/data/board.json  # 200
   curl -s https://sledjobs.com/ | grep -c "Open to all"                         # 1: the landing page, open copy
   curl -s -o /dev/null -w "%{http_code}\n" "https://sledjobs.com/claim?co=axon"  # 403: the sign-in card
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/api/me           # 403
   curl -s -o /dev/null -w "%{http_code}\n" https://sledjobs.com/admin/           # 302 to Access
   curl -s https://sledjobs.com/robots.txt | grep -c "^Disallow"                 # 7
   ```

**Any time, before or after the flip** (neither waits on the other):
- **§5b, visitor counts** (Cloudflare Web Analytics, about 5 minutes).
- **§2b, the old name's mail lock** (`solesourcejobs.com`'s SPF and DMARC
  records, and the optional "no mail here" MX). Its pages already go to
  sledjobs.com in code; the mail records are yours.

**Rollback (about two minutes):** set `BOARDS_OPEN = false`, commit, push.
One deploy later the boards, the company pages and their data ask for a
sign-in again, and `robots.txt` and the sitemap go back to the front page
alone. A dashboard rollback (Pages → Deployments → an earlier deployment →
**Rollback to this deployment**) is faster, but the next push to main (the
daily refresh workflow pushes every morning) deploys whatever main says, so
commit the switch back as well.

**Never, at launch or in a rollback:** clear the Path on the Access
application (it must stay `admin`: cleared, Access would answer every page
with a policy that admits only you, and lock every member, the landing page,
`/signin` and every alert's "Stop these emails" link out), or create a
second Access application (the code accepts exactly one audience tag,
`functions/_access.js`). Access stays on `/admin` throughout.

## 5b. Visitor counts: Cloudflare Web Analytics (~5 minutes, any time)

The owner's pick, 2026-12-11: "Cloudflare Web Analytics (free, no
cookies)". The code is in and OFF: with no token set, no page changes.
Once set, the beacon goes on the pages a visitor reads (the board, the
company, state and conference pages, the front page, the 404) and never on
the alerts, claim, sign-in, admin or beta pages, or Job Hunter's sign-in
hand-off (`/oidc/authorize`). Each counted page's policy
names the beacon's two hosts (`scripts/csp.py` `COUNTED`). Why a snippet
rather than automatic setup: `counted()` in `functions/_middleware.js`.
1. dash.cloudflare.com → **Analytics & Logs** → **Web Analytics** →
   **Add a site** → `sledjobs.com`. Choose the **JS snippet** setup, not
   automatic, and copy the token from the snippet it shows (the 32 letters
   and digits after `"token":`). If `sledjobs.com` is already listed with
   automatic setup on, open it → **Manage site** and turn automatic setup
   off. Also check Workers & Pages → `solesource` → **Metrics** → Web
   Analytics is not enabled there. Either one left on counts a page twice
   and puts a beacon on the alerts page.
2. Workers & Pages → `solesource` → **Settings** → **Variables and Secrets**
   → **Production** → **Add** → Type **Text**, Name `CF_BEACON_TOKEN`,
   Value the token → **Save**. Then push or retry the latest deployment: a
   Function reads a new variable only after the next deployment (§3b).
3. Verify: `curl -s https://sledjobs.com/ | grep -c beacon.min.js` answers
   `1`; `curl -s https://sledjobs.com/signin | grep -c beacon.min.js` answers
   `0`. Counts appear under Web Analytics within minutes.
To stop: delete the variable and redeploy.

## 6. The in-page submission form (~3 min, optional)

`functions/api/submit.js` lets someone add a company **without** a GitHub
account: the form on the site opens the same issue the template does. It works
with no setup, degrading to "submit it on GitHub instead" - so the only thing
this step buys is that a visitor never has to leave the site or make an
account.

- GitHub → Settings → Developer settings → **Fine-grained tokens** → new token,
  scoped to **this repository only**, permission **Issues: Read and write**,
  nothing else. Set an expiry you will actually renew. Make it on the
  repository owner's own account (or a collaborator's): the workflow reviews
  automatically only issues opened by the owner, a member or a collaborator,
  so the form's issues count as yours, and an issue a stranger opens with the
  template waits for a person (§3b).
- Cloudflare Pages → the project → Settings → **Variables and Secrets** → add
  `GITHUB_SUBMIT_TOKEN` as an **encrypted** variable (Production, and Preview
  if you want it there too), then redeploy so it takes effect.

The endpoint refuses anything that is not an http(s) URL with a real hostname,
carries a honeypot field against form bots, defuses `@mentions` so a
submission cannot ping anyone, and never passes GitHub's error text back to an
anonymous caller. Nothing it receives reaches the dataset: the bot re-derives
every field from the company's own site, and merging stays a human action.

## 7. The web admin (~5 min, two steps IN ORDER)

sledjobs.com/admin is the judgment half of the admin - Vendor scope
and Wrong bucket - workable from any browser, phone included. Rulings
commit to the repo as you, and the daily run applies them with validation.
It ships fail-closed: until both steps below are done, the page is
read-only and every ruling is refused.

1. **Access first.** Zero Trust -> Access -> Applications -> Add ->
   Self-hosted. Application domain: `sledjobs.com`, path: `admin`.
   Policy: your email (and later your employee's), one-time PIN. This is
   what makes the ruling endpoint trust the request; without it, writes are
   refused with "not behind Access".
2. **Then the token.** GitHub -> Settings -> Developer settings ->
   Fine-grained tokens -> new token scoped to ONLY westjw/govtech-dock with
   **Contents: Read and write** (this is more power than the submit token -
   it can write repo files - which is why Access must exist first).
   Cloudflare Pages -> solesource -> Settings -> Variables and Secrets ->
   add `GITHUB_ADMIN_TOKEN`, encrypted, Production. Redeploy to take effect.

Step 1 is done (1b, verified 2026-09-03), so this window is closed; the
paragraph is kept for what it protected. Before it, the /admin page was
publicly viewable. It shows
only company names, descriptions and queue proposals - the same facts the
public board serves - and nothing on it can write.

That is all of it. Nothing in this file can be done from this machine without
your credentials, which is the correct reason it has not been done.
