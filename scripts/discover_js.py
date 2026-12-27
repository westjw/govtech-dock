"""Find the ATS behind a JS-walled careers page, by rendering it.

  pip install playwright && python -m playwright install chromium
  python scripts/discover_js.py            # every company currently Unknown
  python scripts/discover_js.py noats      # only those with no ATS on file
  python scripts/discover_js.py js         # only those with a URL that won't parse

NOT part of the weekly refresh, and deliberately so. A JS board fetches its
listings from a JSON endpoint; this renders the page, watches the network, and
prints the endpoint. You then write a normal `ats` entry into companies.json
and `refresh.py` reads it with plain requests forever after - so the browser is
a one-off discovery tool and CI stays stdlib-only.

Read-only: prints findings, writes nothing. Verify a slug with a real fetch
before trusting it - `lever` slugs are lowercase, and a careers link that goes
off-site sometimes lands on a *different company's* board.

A SITE THAT REFUSED THE CRAWLER IS LEFT ALONE, AND THIS RUNS ON GITHUB
(2026-12-25, the owner's "comply with cloudflare"). Cloudflare's verified-bot
review asked that a refused target is never retried from another machine,
network or browser - and every company this reads is one the crawler could
not read. So a company whose hiring note records a refusal (render_fetch.
refusal_note: a 401, 403, 429 or challenge), or that discovery files as
blocked (admin's Blocked queue: discovery_log's retry_soon or a "blocked at"
note), is skipped and counted; and it will not run off GitHub Actions
(GITHUB_ACTIONS=true) unless --local-ok is passed.
"""
import asyncio, json, os, re, sys
from urllib.parse import urljoin, urlparse

import pathlib
REPO = str(pathlib.Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import render_fetch  # noqa: E402  browser_env (no secret in a browser's environment), UA

ATS_URL_PATS = [
    ("ashby",   r"(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?(?:embed\?org=)?([a-z0-9._-]+)"),
    ("greenhouse", r"(?:boards|job-boards|api)[-.]?greenhouse\.io/(?:v1/boards/)?(?:embed/job_board(?:/js)?\?for=)?([a-z0-9_-]+)"),
    ("lever",   r"(?:jobs|api)\.lever\.co/(?:v0/postings/)?([a-z0-9_-]+)"),
    ("workable", r"([a-z0-9-]+)\.workable\.com|apply\.workable\.com/api/v3/accounts/([a-z0-9-]+)|apply\.workable\.com/([a-z0-9-]+)"),
    ("recruitee", r"([a-z0-9-]+)\.recruitee\.com"),
    ("breezy",  r"([a-z0-9-]+)\.breezy\.hr"),
    ("smartrecruiters", r"(?:api|careers)\.smartrecruiters\.com/(?:v1/companies/)?([A-Za-z0-9_-]+)"),
    ("workday", r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com"),
    ("rippling", r"ats\.rippling\.com/([a-z0-9-]+)"),
    ("jazzhr",  r"([a-z0-9-]+)\.applytojob\.com"),
    ("bamboohr", r"([a-z0-9-]+)\.bamboohr\.com"),
    ("icims",   r"([a-z0-9-]+)\.icims\.com"),
    ("paylocity", r"recruiting\.paylocity\.com/[Rr]ecruiting/[Jj]obs/[^/]+/([A-Za-z0-9-]+)"),
    ("trinethire", r"app\.trinethire\.com/companies/([0-9]+-[a-z0-9-]+)"),
    ("jobvite", r"jobs\.jobvite\.com/([a-z0-9-]+)"),
    ("pinpoint", r"([a-z0-9-]+)\.pinpointhq\.com"),
    ("dover",   r"app\.dover\.io/([A-Za-z0-9-]+)"),
    ("teamtailor", r"([a-z0-9-]+)\.teamtailor\.com"),
    # (a tenant's slug in any address of its own, <slug>.hire.trakstar.com or
    # the old <slug>.recruiterbox.com, the host's end pinned as the finder
    # pins it; a label of the vendor's own is left out here for the few it
    # names and, in fingerprint(), by the finder's own test of what a vendor's
    # furniture is (find_site_boards._furniture), so this never reads a slug
    # the finder would refuse - and, for a tenant named 'hire', reads less)
    ("trakstar", r"(?<![a-z0-9.-])(?!(?:www|app|api|hire|blog|help|support|learn|status|go|info|mail)\."
                 r"(?:hire\.trakstar|recruiterbox)\.com)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
                 r"\.(?:hire\.trakstar|recruiterbox)\.com(?![a-z0-9-])(?!\.[a-z0-9])"),
    ("personio", r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)"),
    ("hrmdirect", r"([a-z0-9-]+)\.hrmdirect\.com"),
    ("adp",     r"workforcenow\.adp\.com/mascsr/default/mdf/recruitment/recruitment\.html\?cid=([a-f0-9-]+)"),
    ("successfactors", r"([a-z0-9-]+)\.(?:successfactors|sapsf)\.com"),
    ("taleo",   r"([a-z0-9-]+)\.taleo\.net"),
    # (the hosted site's slug, which ats.fetch_clearcompany reads; never
    # <label>.clearcompany.com, the tenant host robots.txt closes, or
    # careers-content / cc-client-cdn, which serve every site's assets)
    ("clearcompany", r"apply\.clearcompany\.com/([A-Za-z0-9-]+)"),
    # (a link to the hosted board, its feed or a posting, or any page of the
    # widget's, the iframe among them; the script loader, whose slug is the
    # last argument of the first call after its address closed '})(', '}('
    # or '}', with no other function between - the three forms
    # find_site_boards reads, with its guards: no host ending in
    # jobscore.com's, no slug run into an underscore, never JobScore's own
    # 'jobscore', and no call taken from another snippet; 2026-11-24. The
    # finder also holds the address to the loader's own third parameter,
    # which a pattern whose first group is the slug cannot name here)
    ("jobscore", r"(?<![a-z0-9.-])(?:(?:careers|www|hire|widgets)\.)?jobscore\.com/(?:careers|jobs)/"
                 r"(?!jobscore(?![a-z0-9_-]))([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?![a-z0-9_-])"
                 r"|(?<![a-z0-9.-])careers\.jobscore\.com/jobs/['\"]\s*\+\s*[A-Za-z_$][\w$]{0,40}\s*\+\s*"
                 r"['\"]/widget\.js['\"](?:(?!function\b|=>)[^<]){0,2000}?\}\s*\)?\s*\(\s*"
                 r"document\s*,\s*['\"]script['\"]\s*,\s*['\"](?!jobscore['\"])"
                 r"([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)['\"]\s*\)"),
    ("polymer", r"([a-z0-9-]+)\.polymer\.co"),
    # (an Eightfold career site's list, which its page asks for on the
    # employer's own host or the shared app.eightfold.ai: the group it asks
    # with - the ref is https://<that host>/careers?domain=<group>, the group
    # held to the page's own window._EF_GROUP_ID; never a bare eightfold.ai)
    ("eightfold", r"/api/pcsx/(?:search|position_details)\?(?:[^\s\"'<>#]{0,800}?&)?"
                  r"domain=([a-z0-9][a-z0-9.-]{0,252})"),
]

# third-party junk that matches "job|career" but isn't a board
NOISE = re.compile(r"userway|google|linkedin|facebook|doubleclick|hubspot|segment|"
                   r"cookiebot|onetrust|gtm|analytics|cloudflare|sentry|intercom|"
                   r"drift|qualified|6sense|demandbase", re.I)

CAREER_LINK = re.compile(r"career|job|opening|position|join|work-with|we-are-hiring", re.I)


def vendor_furniture(slug):
    """True for a label that is a vendor's own host and no customer (cdn,
    static, docs, login, ...), by the finder's own table: one list of what
    that is, kept in find_site_boards, not a second one here."""
    if REPO + "/scripts" not in sys.path:
        sys.path.insert(0, REPO + "/scripts")
    import find_site_boards
    return find_site_boards._furniture(slug)


def fingerprint(text):
    hits = {}
    for name, pat in ATS_URL_PATS:
        for m in re.finditer(pat, text, re.I):
            if NOISE.search(m.group(0)):
                continue
            slug = next((g for g in m.groups() if g), "")
            if slug and slug not in ("www", "jobs", "careers", "api", "apply"):
                # (a Trakstar Hire tenant's slug is one label of an address of the
                # vendor's own, so a label of the vendor's furniture is no tenant,
                # nor is the vendor's own name: the finder's two refusals, _slug's)
                if name == "trakstar" and (slug.lower() == name or vendor_furniture(slug)):
                    continue
                hits.setdefault(name, slug)
    return hits


async def load(ctx, url, seen):
    # every page this opens asks robots.txt first, the start page and every
    # careers link it follows, at every redirect hop, the way render_fetch
    # does and for the same reasons (owner's ruling, 2026-10-09; robots.py),
    # and every request the page makes after it (only_allowed, 2026-12-25)
    if REPO + "/scripts" not in sys.path:
        sys.path.insert(0, REPO + "/scripts")
    import ats
    import robots
    # a host refused this run is not opened (2026-12-25, "comply with cloudflare")
    earlier = render_fetch.refused_earlier(url)
    if earlier:
        return "", "", [], f"refused earlier this run ({earlier})"[:160]
    try:
        url = await asyncio.to_thread(ats.resolve, url)
    except ats.RobotsRefused:
        return "", "", [], "robots.txt asks crawlers not to read this site"
    except Exception as e:
        return "", "", [], str(e)[:160]
    earlier = render_fetch.refused_earlier(url)
    if earlier:
        return "", "", [], f"refused earlier this run ({earlier})"[:160]
    page = await ctx.new_page()
    # hosts that answered this page with a refusal (render_fetch.note_refusal)
    refused: dict = {}
    # the page's own document, aborted by the route as a challenge
    # (render_fetch.pass_through_async, 2026-12-26)
    stopped: dict = {}

    async def only_allowed(route):
        # EVERY REQUEST ASKS robots.txt, not only a document (2026-12-25, the
        # owner's "comply with cloudflare"): a JS board's list is an XHR to a
        # JSON endpoint, and api.smartrecruiters.com, for one, closes itself
        # to every crawler. A refused request is aborted, and only a request
        # that went out is written down (`seen`): what robots.txt did not let
        # through is never read, its address included.
        # (and nothing to a host refused for the run: render_fetch.may_ask)
        req = route.request
        if not render_fetch.may_ask(req.url, refused) or not await asyncio.to_thread(
                robots.allowed, req.url):
            await route.abort("blockedbyclient")
            return
        if req.resource_type in ("xhr", "fetch", "document", "script"):
            seen.append(req.url)
        # (and every redirect hop of it, asked before it is sent, 2026-12-25,
        # and a challenge never handed to the browser, 2026-12-26:
        # render_fetch.pass_through_async)
        no = await render_fetch.pass_through_async(route, refused)
        if no and render_fetch.top_document(route):
            stopped.setdefault("why", no)
    await page.route("**/*", only_allowed)
    page.on("response", lambda resp: render_fetch.note_refusal(resp, refused))
    try:
        try:
            reply = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            # A PAGE THE ROUTE REFUSED IS A REFUSAL, NOT A PAGE THAT DID NOT
            # LOAD (2026-12-26, "comply with cloudflare"): render_fetch.page_refused
            why = render_fetch.page_refused(url, stopped, refused)
            if why:
                await page.close()
                return "", "", [], f"the page answered the browser with {why}"
            raise
        no = await render_fetch.browser_refused_async(url, reply) or stopped.get("why", "")
        if no:
            # A PAGE THAT REFUSED THE BROWSER is a refusal, not a page to read
            # (2026-12-25): nothing is kept off it
            await page.close()
            return "", "", [], f"the page answered the browser with {no}"
        try:
            await page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        await page.wait_for_timeout(1500)
        # A REFUSAL IS ASKED BEFORE robots.txt IS (2026-12-26, "comply with
        # cloudflare"; review round 8): the page's own document refused by the
        # route while it drew, its host refusing the page (a frame, an XHR or
        # an <object> the route refused as a challenge: challenge_seen) or the
        # run, a challenge title. robots.allowed answers no for a host refused
        # this run, so asked first it told each of those as robots.txt closing
        # the site; and the reason is kept whole enough to say "challenge"
        # (cut at 60 it ended "a challe").
        if stopped.get("why"):
            no = f"the page answered the browser with {stopped['why']}"
        else:
            no = await render_fetch.challenge_seen(page, refused)
            earlier = "" if no else render_fetch.refused_earlier(page.url)
            if earlier:
                no = f"the site refused the crawler this run ({earlier[:80]})"
        if no:
            await page.close()
            return "", "", [], no[:160]
        if not await asyncio.to_thread(robots.allowed, page.url):
            await page.close()
            return "", "", [], "robots.txt asks crawlers not to read this site"
        dom = await page.content()
        try:
            text = await page.inner_text("body")
        except Exception:
            text = ""
        links = await page.eval_on_selector_all(
            "a[href]", "els => els.map(e => e.href)")
        await page.close()
        return dom, text, links, None
    except Exception as e:
        await page.close()
        return "", "", [], str(e)[:160]


async def probe_one(browser, comp, sem):
    cid = comp["id"]
    site = (comp.get("website") or "").rstrip("/")
    ref = comp["ats"].get("ref")
    start = ref if isinstance(ref, str) and ref.startswith("http") else site
    if not start:
        return cid, "-", {}, [], "no website", 0
    async with sem:
        ctx = await browser.new_context(
            # names itself (owner's ruling, 2026-10-09), in render_fetch.UA's
            # words: one honest identity for every browser of ours (2026-12-25,
            # the owner's "comply with cloudflare")
            user_agent=render_fetch.UA,
            # no service worker, no WebSocket, no other window, no worker
            # (2026-12-25, "comply with cloudflare": render_fetch.no_sockets,
            # only_this_page, no_workers)
            service_workers="block",
            viewport={"width": 1280, "height": 900})
        await render_fetch.no_sockets_async(ctx)
        await render_fetch.only_this_page_async(ctx)
        await render_fetch.no_workers_async(ctx)
        seen, best_text, err = [], 0, None
        try:
            dom, text, links, err = await load(ctx, start, seen)
            best_text = len(text)
            hits = fingerprint("\n".join(seen) + "\n" + dom)
            # follow the site's own careers links (incl. off-site ATS links)
            cand, host = [], urlparse(start).netloc
            for h in links:
                # a JS-built page can put an object where an href belongs;
                # one framework's router did exactly that and killed a whole
                # batch 79 companies in
                if not isinstance(h, str):
                    continue
                if not CAREER_LINK.search(h) or NOISE.search(h):
                    continue
                if urlparse(h).netloc != host:      # off-site => likely the ATS itself
                    cand.insert(0, h)
                else:
                    cand.append(h)
            tried = 0
            for u in dict.fromkeys(cand):
                if hits or tried >= 3:
                    break
                tried += 1
                d2, t2, l2, e2 = await load(ctx, u, seen)
                best_text = max(best_text, len(t2))
                hits = fingerprint("\n".join(seen) + "\n" + d2)
                if hits:
                    start = u
                    break
            api = [u for u in seen
                   if re.search(r"(job|career|position|opening|posting|requisition)", u, re.I)
                   and not NOISE.search(u) and ("api" in u.lower() or ".json" in u.lower())]
        finally:
            await ctx.close()
        return cid, start, hits, api[:3], err, best_text


def blocked_ids(log: dict) -> set:
    """The companies discovery files as blocked: the desk's Blocked queue
    (admin._probe: the log's retry_soon, or a note with one of admin's
    BLOCKED_MARKERS - "blocked at", "could not fetch", "gave up after")."""
    import admin
    return {cid for cid in (log or {}) if admin._probe(cid, log)["state"] == "blocked"}


def left_alone(companies: list, log: dict) -> tuple[list, list]:
    """(the companies this may draw, the ones it leaves alone): a company
    whose hiring note records a refusal (render_fetch.refusal_note), or in
    discovery's blocked set (blocked_ids), is never drawn (2026-12-25, the
    owner's "comply with cloudflare": a site that refused the crawler is not
    asked again by a browser, from any machine)."""
    walled = blocked_ids(log)
    keep, alone = [], []
    for c in companies:
        note = (c.get("hiring") or {}).get("note") or ""
        (alone if c.get("id") in walled or render_fetch.refusal_note(note) else keep).append(c)
    return keep, alone


def may_run(argv: list, env=None) -> str:
    """"" when this may run here, else why not: on GitHub Actions only
    (GITHUB_ACTIONS=true), or with --local-ok (2026-12-25, the owner's
    "comply with cloudflare": a site GitHub's crawl could not read is not
    read again from the owner's machine)."""
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") == "true" or "--local-ok" in argv:
        return ""
    return ("discover_js runs on GitHub Actions only (GITHUB_ACTIONS=true): a company the "
            "crawler could not read is not drawn from another machine. Pass --local-ok to "
            "run here; a refused or blocked company is skipped either way.")


async def main():
    no = may_run(sys.argv)
    if no:
        print(no, file=sys.stderr)
        return 2
    from playwright.async_api import async_playwright
    cs = json.load(open(REPO + "/data/companies.json"))
    targets = [c for c in cs if c["hiring"]["status"] == "Unknown"]
    try:
        log = json.load(open(REPO + "/data/discovery_log.json"))
    except (OSError, ValueError):
        log = {}
    targets, alone = left_alone(targets, log)
    print(f"{len(alone)} company(ies) left alone: their site refused the crawler or "
          f"discovery files them as blocked", flush=True)
    grp = sys.argv[1] if len(sys.argv) > 1 else None
    if grp == "noats":
        targets = [c for c in targets if c["ats"]["type"] == "unknown"]
    elif grp == "js":
        targets = [c for c in targets if c["ats"]["type"] != "unknown"]
    # --limit N bounds the run. One long unbounded Chromium session is how a
    # discovery tool turns into a machine-killer; a bounded batch is a
    # measurement you can repeat.
    if "--limit" in sys.argv:
        n = int(sys.argv[sys.argv.index("--limit") + 1])
        targets = targets[:n]
    print(f"rendering {len(targets)} companies\n", flush=True)
    sem = asyncio.Semaphore(2)
    async with async_playwright() as p:
        # no secret in it, and no site it can reach itself (render_fetch.launch_args)
        browser = await p.chromium.launch(env=render_fetch.browser_env(), args=render_fetch.launch_args())
        res = await asyncio.gather(*[probe_one(browser, c, sem) for c in targets])
        await browser.close()
    found = 0
    for cid, url, hits, api, err, n in sorted(res, key=lambda r: (not r[2], r[0])):
        if hits:
            found += 1
            print(f"ATS {cid:<26} " + "  ".join(f"{k}={v!r}" for k, v in hits.items()))
            print(f"    {url}")
        elif api:
            print(f"API {cid:<26} {api[0][:120]}")
        else:
            print(f"--  {cid:<26} {n} chars" + (f", error: {err}" if err else "") + f"  ({url})")
    print(f"\n{found}/{len(res)} fingerprinted")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
