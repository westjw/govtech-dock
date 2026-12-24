/* Give every address its own title, description and share card.
 *
 * The site is one index.html, so every url on it shared ONE <title> and had no
 * description and no card at all. A role dropped into a Slack channel or a
 * LinkedIn comment unfurled as a naked link that told nobody what it was, and
 * a crawler saw the same page whatever it asked for. That is not a small
 * cosmetic gap: it is the difference between 2,113 company records being
 * findable and being invisible.
 *
 * HTMLRewriter streams, so this rewrites the head as the page flows past
 * without buffering it. The body is untouched - the app still renders
 * everything client-side exactly as before, and a visitor with JavaScript sees
 * no difference. This is for the readers that never run it.
 *
 * WHAT IT WILL NOT DO. It never invents. A posting whose office we do not know
 * gets no place in its description, a company with nothing open gets no count,
 * and an id that names nothing falls through to the site defaults rather than
 * writing a title about a thing that does not exist. The index it reads is
 * built by build_site.py from the same board.json the page reads, so the two
 * can never disagree about what a role is called.
 */
import { SITE, DOMAIN, NAME, WHAT, OLD_DOMAIN } from "./_brand.js";
import { gate } from "./_gate.js";
import { secure, pageLike } from "./_csp.js";
import { themed } from "./_signin_page.js";
import { SWITCH_MARK } from "./_card.js";
import { signedIn } from "./_identity.js";
import { ownerTag } from "./api/saved.js";
import { json } from "./_mail.js";
import { readsSaved, withCors } from "./_cors.js";

/* WHOSE SAVED LIST THIS BROWSER SHOULD HOLD, told to the page before it draws
 * one (2026-11-18). The board keeps a copy of the signed-in person's saved
 * roles in the browser; on a shared or borrowed machine that copy may be the
 * last person's, and the board must know that BEFORE it paints a single
 * bookmark, not when /api/saved answers a moment later (review, 2026-11-18).
 * So every page carries the account's tag - a hash, never the address, the
 * same tag /api/saved answers with - in a cookie the page's script can read.
 * Signed out, the cookie goes. */
export const OWNER_COOKIE = "__Host-sj_owner";
/* On EVERY page answer: a 200, the bare 304 a revalidated page comes back as
 * (it has no content-type, and the board's own load is usually one - second
 * review, 2026-11-18: the first version skipped them, so a cached board kept
 * a stale tag), and the gate's own sign-in card and landing page. Refreshed
 * each time, so it never outlives the sign-in. Marked private: a response
 * that sets one person's cookie must never sit in a shared cache. The board
 * treats the cookie as a fast path only - the account /api/saved answers
 * for is the authority (index.html, claimAtLoad and adopt). */
export async function withOwner(res, request, env) {
  let tag = "";
  try {
    const me = await signedIn(request, env);
    if (me && me.email) tag = await ownerTag(me.email);
  } catch (e) { tag = ""; }
  const out = new Response(res.status === 304 || res.status === 204 ? null : res.body, res);
  out.headers.append("Set-Cookie", tag
    ? `${OWNER_COOKIE}=${tag}; Path=/; Max-Age=${30 * 86400}; Secure; SameSite=Lax`
    : `${OWNER_COOKIE}=; Path=/; Max-Age=0; Secure; SameSite=Lax`);
  // NEVER IN A SHARED CACHE, and never weaker than what was there: a
  // response the gate marked no-store stays no-store (its landing page and
  // refusals are), a public one becomes private, and one with no rule is
  // private and revalidated
  const cc = out.headers.get("Cache-Control") || "";
  if (!/\bno-store\b/i.test(cc)) {
    out.headers.set("Cache-Control", !cc ? "private, no-cache"
      : /\bpublic\b/i.test(cc) ? cc.replace(/\bpublic\b/i, "private")
      : /\bprivate\b/i.test(cc) ? cc : `private, ${cc}`);
  }
  return out;
}
function pathOf(request) {
  let path = new URL(request.url).pathname;
  try { path = decodeURIComponent(path); } catch { /* as sent */ }
  return path;
}

/* THE READER'S LIGHT OR DARK on a sign-in page (owner, 2026-11-14). The
 * pages are drawn dark with an empty switch (functions/_signin_page.js); the
 * request, which only this middleware holds, says which the reader chose. */
async function themeSignin(res, request) {
  let path = new URL(request.url).pathname;
  try { path = decodeURIComponent(path); } catch { /* as sent */ }
  if (!/^\/signin(\/|$)/.test(path) || res.status === 304) return res;
  if (!(res.headers.get("content-type") || "").includes("text/html")) return res;
  const html = await res.text();
  if (!html.includes(SWITCH_MARK)) return new Response(html, res);
  return new Response(request.method === "HEAD" ? null : themed(html, request), res);
}

// data/brand.json "what", through _brand.js: written once (check_brand)
const TAGLINE = WHAT;
// the same line inside a sentence: "which tracks open roles at ..."
const WHAT_IN = WHAT.charAt(0).toLowerCase() + WHAT.slice(1);

/* The index is a static asset of this same deployment, read through
 * env.ASSETS: no network hop, and no second trip through this middleware.
 * It used to be a fetch() of our own public url, cached an hour per edge.
 * While the site is signed-in only (functions/_gate.js) that fetch carries
 * no sign-in, so the gate - or Access in front of it - refused it and every
 * page fell back to the default title. The fetch() remains only for a
 * runtime with no ASSETS binding. */
async function index(env, request, which) {
  const url = new URL(request.url);
  url.pathname = `/meta-${which}.json`;
  url.search = "";
  const res = (env && env.ASSETS)
    ? await env.ASSETS.fetch(url.toString())
    : await fetch(url.toString(), { cf: { cacheTtl: 3600, cacheEverything: true } });
  // NULL MEANS "COULD NOT READ IT", and the caller must not confuse that with
  // "read it, and the thing is not in it". Those are the two facts this whole
  // repository exists to keep apart, and here the difference is 4,439 pages.
  if (!res.ok) return null;
  try { return await res.json(); } catch { return null; }
}

/* Own property only.
 *
 * `idx.roles[role]` walks the prototype chain, so ?role=constructor,
 * ?role=toString, ?role=valueOf and ?role=__proto__ all return a truthy
 * function, sail past the `!r` guard, and render
 * `<title>undefined at undefined - SLED JOBS</title>` with a self-canonical
 * and no noindex. An indexable page asserting a company that does not exist,
 * reachable from the address bar - "never invent a fact to fill a field",
 * defeated by a URL. */
const own = (o, k) => (o && Object.hasOwn(o, k)) ? o[k] : undefined;

const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* JOB MARKUP FOR GOOGLE IS OFF (owner, 2026-10-08). Google's JobPosting rules
 * require "the full description of the job", and on that day this board kept
 * no ad text - every block carried one generated sentence, which Google says
 * can bring a manual action against the site. STILL OFF, AND STILL HIS CALL:
 * the ads are on file since 2026-12-24 (data/jd/, shown on the role's page),
 * but jobLd() below still writes the generated sentence, not the ad, and
 * whether to send other employers' ads to Google is a question for the owner
 * (open problem co-jd-google-for-jobs-markup). jobLd() and build_site's `ld`
 * flags stay, and keep their guards. */
const JOB_MARKUP = false;

/* What this address is, or null to leave the defaults alone. */
/* The keys index.html writes for the job board (URLKEYS, plus the quota
 * pill, the where segment, the pay set-aside and the page). An address
 * carrying any of them is the jobs tab, as tabFromUrl reads it. quota=1 is
 * the pill switched on (2026-12-08, when the board opened on every SLED
 * role); any=1, the pill switched off before that day, is still read so an
 * old link keeps its title. */
const BOARD_KEYS = ["q", "fam", "sec", "st", "off", "reg", "sen", "us", "mode",
  "src", "pay", "since", "sort", "quota", "any", "where", "paynone", "p", "near", "mi"];

export async function describe(request, env) {
  const u = new URL(request.url);
  // ONLY THE APP AT "/" READS ?role= ?co= ?e= ?tab= AND THE BOARD'S KEYS.
  // Every company page links to /claim?co=<id>, and that ?co= rewrote the
  // claim form's title, canonical and preview as the company's page (launch
  // audit 3, 2026-10-09). Any other path keeps its own head.
  if (u.pathname !== "/") return null;
  const role = u.searchParams.get("role");
  const co = u.searchParams.get("co");
  let tab = u.searchParams.get("tab");

  if (role) {
    const idx = await index(env, request, "roles");
    // WE COULD NOT READ THE INDEX IS NOT THE ROLE IS GONE.
    //
    // index() returns null when the asset answers non-200 or unparseable JSON:
    // a deploy mid-flight, a WAF page, a 503. The gone-role branch below tests
    // `!r`, and with a null index EVERY role is falsy - so one failed fetch of
    // our own file would serve "That role is no longer listed" with noindex on
    // all 4,439 role pages at once, days after submitting every one of them to
    // Google.
    //
    // That is the asymmetric error at its largest available scale, and it is
    // the same shape as reporting a page we could not read as a company with
    // no jobs. When the index is unreadable we fall through to the site
    // defaults: no claim about this role either way, and nothing marked
    // noindex.
    if (!idx || !idx.roles) return null;
    let r = own(idx.roles, role);
    // A LINK SHARED BEFORE THE ID CHANGED IS NOT A ROLE THAT IS GONE.
    //
    // Posting ids gained a url+location hash on 2026-08-23, so every link
    // shared, saved or EMAILED before that date asks for a prefix of the id it
    // wants. index.html has resolved those by prefix since the day the ids
    // changed; this file did not, and once the gone-role branch existed those
    // urls started serving "That role is no longer listed" with noindex over a
    // page whose body was rendering the live role. digest.py built its links
    // from p["id"], so every alert email sent before 08-23 carries one.
    //
    // A neutral head became a false one, which is worse than the soft 404 the
    // branch was added to prevent.
    //
    // "<asked>::<anything>" and nothing looser, exactly as index.html has it: a
    // bare startsWith would answer a request for "acme::Account Executive"
    // with "acme::Account Executive Assistant", a different job at the same
    // company and indistinguishable from a correct answer.
    if (!r) {
      const pre = role + "::";
      for (const k of Object.keys(idx.roles)) {
        if (k.startsWith(pre)) { r = idx.roles[k]; break; }
      }
    }
    // A ROLE THAT IS GONE MUST NOT BE INDEXED, and this only started mattering
    // when the sitemap grew role pages.
    //
    // Until 2026-08-30 the sitemap listed 468 addresses and not one job page,
    // so nothing sent a crawler at ?role= and a stale id was a page almost
    // nobody reached. It now lists 4,439 of them, which is the point - the
    // JobPosting markup was live and undiscoverable - but it also means Google
    // will fetch every one, and postings come off this board by the hundred:
    // 141 in a single run last week.
    //
    // A gone role answers 200 with the app's generic title. That is a SOFT
    // 404, the shape search engines penalise a domain for, and it would arrive
    // at scale within days of the first crawl. `noindex` is the honest answer:
    // the page still renders and still says the role is no longer listed, it
    // simply stops claiming to be an indexable job posting.
    if (!r) {
      return {
        noindex: true,
        title: `That role is no longer listed \u00b7 ${NAME}`,
        // the edge cannot see the company's board state, so it names both
        // causes, ours included (launch audit 3)
        desc: `This posting has come off ${NAME}. It may have been filled, the `
            + `company's job board may have stopped listing it, or we may no `
            + `longer be able to read that board.`,
        canonical: `${SITE}/`,
        image: `${SITE}/assets/og/jobs.png`,
      };
    }
    const where = r.w ? ` in ${r.w}` : "";
    return {
      ld: JOB_MARKUP && r.ld ? jobLd(role, r, SITE) : null,
      title: `${r.t} at ${r.c} · ${NAME}`,
      desc: `${r.c} is hiring a ${r.t}${where}. Found on ${NAME}, which tracks `
          + WHAT_IN,
      canonical: `${SITE}/?role=${encodeURIComponent(role)}`,
      image: `${SITE}/assets/og/jobs.png`,
    };
  }

  if (co) {
    const idx = await index(env, request, "companies");
    const c = own(idx && idx.companies, co);
    if (!c) return null;
    // The count is a fact about today and the card may be cached for longer
    // than today, so it is said only when there is something to say and never
    // as a number in the title.
    // Every open role (r), and how many of them carry a quota (q) where any
    // do (2026-12-08: the board is every SLED role). It once called all r
    // "sales" (launch audit 2); "sales" is still said only of the q.
    const open = c.r ? ` ${c.r} open role${c.r === 1 ? "" : "s"} right now`
      + (c.q ? `, ${c.q} of them ${c.q === 1 ? "a sales role" : "sales roles"} with a quota.` : ".") : "";
    return {
      title: `${c.n} · ${NAME}`,
      // a stop only where the text has none: "used by 170+ airports.." (audit 3)
      desc: (c.d ? c.d.replace(/\s+/g, " ").trim().replace(/([^.!?\u2026])$/, "$1.") : `${c.n} sells into ${c.s || "state and local government"}.`)
          + open,
      // A company with an opening has a prerendered page at /c/<id>.html with
      // the facts in its HTML. That is the canonical one, so the app view and
      // the static page do not compete for the same company. Companies with
      // nothing open have no static page, and ?co= is their only address.
      // Extensionless: Cloudflare 308s /c/<id>.html to /c/<id>, so the .html
      // form was a canonical pointing at a redirect back to the page that
      // declared it. See write_crawl_files.
      canonical: c.p ? `${SITE}/c/${encodeURIComponent(co)}`
                     : `${SITE}/?co=${encodeURIComponent(co)}`,
      image: `${SITE}/assets/og/companies.png`,
    };
  }

  // THE TABS THE APP HAS (index.html's TABS), and only those. This named
  // "market" and "alerts", which the app does not have: a shared "Market
  // intel" preview opened the job list, and Google was handed two copies of
  // /?tab=jobs, while the real map and intel tabs got no description, no
  // canonical and no card (launch audit, 2026-10-06). Alerts is its own page,
  // /alerts. Each key's card is assets/og/<key>.png (check_share_cards).
  const TABS = {
    jobs: ["Jobs at govtech companies", TAGLINE],
    companies: ["Govtech companies", "The companies selling technology to state and local government, and which of them are hiring."],
    conferences: ["Govtech conferences", "Where these companies exhibit, with dates, so you know which floor to stand on."],
    saved: null,
  };
  // AN ADDRESS THAT NAMES NO TAB IS NOT ALWAYS HOME (launch audit 2,
  // 2026-10-09). The app opens a conference panel at ?e=<tag> and writes the
  // job board's filters with no tab (?us=us, ?st=TX&us=us), and every one of
  // them was titled and canonicalised as https://sledjobs.com/. Read them the
  // way index.html's tabFromUrl does.
  const ev = u.searchParams.get("e");
  if (ev && !role && !co && !tab) {
    const idx = await index(env, request, "events");
    const e = own(idx && idx.events, ev);
    if (e && e.p) {
      return {
        title: `${e.n}${e.h ? ": who is hiring" : ""} \u00b7 ${NAME}`,
        desc: `${e.l || e.n}.`,
        canonical: `${SITE}/e/${encodeURIComponent(e.p)}`,
        image: `${SITE}/assets/og/conferences.png`,
      };
    }
    tab = "conferences";
  }
  if (!role && !co && !tab) {
    const has = (ks) => ks.some((k) => u.searchParams.has(k));
    if (has(["csec", "ccat", "call", "chire"])) tab = "companies";
    else if (has(BOARD_KEYS)) tab = "jobs";
  }
  if (tab && TABS[tab]) {
    const [t, d] = TABS[tab];
    return {
      title: `${t} · ${NAME}`, desc: d,
      canonical: `${SITE}/?tab=${encodeURIComponent(tab)}`,
      image: `${SITE}/assets/og/${tab}.png`,
    };
  }
  if (!role && !co && (!tab || tab === "home") && u.pathname === "/") {
    return {
      title: `${NAME} · ${TAGLINE}`, desc: TAGLINE,
      canonical: `${SITE}/`, image: `${SITE}/assets/og/home.png`,
    };
  }
  return null;
}

/* JobPosting structured data, on the roles we actually read.
 *
 * Google for Jobs is the one channel that sends high-intent traffic to a board
 * this size. It is also a channel that punishes a lie, so this is emitted only
 * for postings whose description was read (r.ld), never carries a validThrough
 * we do not know, and never claims a salary - the board holds a stated range
 * for some postings, but a range read out of prose is not the same claim as an
 * employer's structured baseSalary and should not be dressed as one.
 */
function jobLd(id, r, site) {
  // datePosted is REQUIRED (Google's JobPosting docs, checked 2026-10-08), and
  // build_site already drops `ld` for a role with no employer date. A cached
  // meta-roles.json from before that change must not reach Google either.
  if (!r.pd) return null;
  const loc = r.ci || r.st
    ? { "@type": "Place",
        address: Object.assign({ "@type": "PostalAddress", addressCountry: "US" },
          r.ci ? { addressLocality: r.ci } : {},
          r.st ? { addressRegion: r.st } : {}) }
    : null;
  const o = {
    "@context": "https://schema.org/",
    "@type": "JobPosting",
    title: r.t,
    description: `${r.c} is hiring a ${r.t}${r.w ? ` in ${r.w}` : ""}.`,
    hiringOrganization: { "@type": "Organization", name: r.c },
    url: `${site}/?role=${encodeURIComponent(id)}`,
    directApply: false,
  };
  // datePosted IS THE EMPLOYER'S OWN DATE, and only theirs. `pd` is written by
  // write_meta_index() from ats.posted_date, which reads whichever publish
  // field each of the seven structured boards actually sends - and returns
  // nothing where a board sends none, which is most of the web. Where it is
  // absent there is no block at all (see the top of this function): the field
  // is required, and a wrong one is worse than none.
  //
  // NEVER `r.d`. That was first_seen, the day WE first saw the row, and 2,183
  // of 3,524 blocks once claimed one of our first two crawl days as the day
  // the employer posted the job. A fact about our crawler dressed as a fact
  // about their hiring. The name is refused explicitly so a future producer
  // writing it back in does not silently reach this line.
  if (r.pd) o.datePosted = r.pd;
  if (loc) o.jobLocation = loc;
  // A JobPosting needs a place or an explicit statement that there is none.
  // `tc` is set only where the posting itself says remote - read verbatim, not
  // inferred - and build_site drops `ld` entirely for a role we cannot put
  // anywhere, so this block is never emitted without one of the two.
  else if (r.tc) o.jobLocationType = "TELECOMMUTE";
  // A remote posting must name a country its applicants may work from.
  // build_site sets `tc` only where the board's own record says US.
  if (!loc && r.tc) o.applicantLocationRequirements = { "@type": "Country", name: "US" };
  return JSON.stringify(o);
}

class Ld {
  constructor(json) { this.json = json; this.done = false; }
  element(el) {
    if (this.done) return;
    this.done = true;
    el.append(`<script type="application/ld+json">${this.json.replace(/</g, "\\u003c")}<\/script>`,
              { html: true });
  }
}

class Head {
  constructor(m) { this.m = m; this.done = false; }
  element(el) {
    if (this.done) return;
    this.done = true;
    const m = this.m;
    el.append(
      (m.noindex ? `<meta name="robots" content="noindex,follow">\n` : "") +
      `<link rel="canonical" href="${esc(m.canonical)}">\n` +
      `<meta name="description" content="${esc(m.desc)}">\n` +
      `<meta property="og:type" content="website">\n` +
      `<meta property="og:site_name" content="${esc(NAME)}">\n` +
      `<meta property="og:title" content="${esc(m.title)}">\n` +
      `<meta property="og:description" content="${esc(m.desc)}">\n` +
      `<meta property="og:url" content="${esc(m.canonical)}">\n` +
      `<meta property="og:image" content="${esc(m.image)}">\n` +
      `<meta name="twitter:card" content="summary_large_image">\n` +
      `<meta name="twitter:title" content="${esc(m.title)}">\n` +
      `<meta name="twitter:description" content="${esc(m.desc)}">\n` +
      `<meta name="twitter:image" content="${esc(m.image)}">\n`,
      { html: true });
  }
}

class Title {
  constructor(m) { this.m = m; }
  element(el) { el.setInnerContent(this.m.title); }
}

/* FRAME PROTECTION AND THE CONTENT SECURITY POLICY live in ./_csp.js:
 * secure() sets X-Frame-Options and frame-ancestors on the token pages and
 * /admin, and the policy for its kind of page on every HTML response. */

/* A BROWSER MAY KEEP WHAT DOES NOT CHANGE BY THE MINUTE. Every request runs
 * this Function, and the free plan allows 100,000 a day across the account. A
 * first visit to the jobs list costs about 21 of them, 18 of those logos, and
 * nothing told a browser it could keep any of it, so every view paid again
 * (launch audit). Images change only when a person replaces one: a day. The
 * board's data changes once a night: five minutes. `private`, so no shared
 * cache ever holds a response the gate let one person see. Only on a GET
 * answered 200 - never an error, a redirect or the gate's own refusal. */
const CACHE_RULES = [
  [/^\/assets\/[^?]+\.(png|jpe?g|gif|webp|svg|ico|avif)$/i, "private, max-age=86400"],
  [/^\/data\/(board\.json|(?:detail|jd)\/[^/]+\.json)$/, "private, max-age=300"],
];

/* AN /admin SPELLED ANOTHER WAY SKIPS ITS DOOR. The Functions router matches
 * functions/admin/_middleware.js against the RAW path, and the asset server
 * decodes it: /%61dmin/data.json, /admin%2Fdata.json and //admin/data.json
 * never met the door and were served the admin's 374 KB of queue data. Latent
 * while the whole site is signed-in; on the pages.dev alias after launch it
 * was the 2026-09-25 leak again (review, 2026-10-09). Any spelling of /admin
 * that is not the plain one is refused here, before anything is served. */
export function disguisedPath(request) {
  const raw = new URL(request.url).pathname;
  // NO REAL ADDRESS HERE ENCODES A SLASH, A BACKSLASH OR A DOT. Those are how
  // a path changes shape between the router, which reads it raw, and the
  // asset server, which decodes it and resolves the dot segments:
  // /x%2F..%2Fadmin/data.json and /.%2Fadmin/data.json reached the queue
  // data past the first version of this check (second review, 2026-10-09).
  if (/%2f|%5c|%2e|\\/i.test(raw)) return true;
  let dec = raw;
  try { dec = decodeURIComponent(raw); } catch { return /admin/i.test(raw); }
  let canon;
  try {
    canon = new URL(dec.replace(/\/{2,}/g, "/"), "https://x.invalid").pathname.toLowerCase();
  } catch { return /admin/i.test(dec); }
  return /^\/admin(\/|$)/.test(canon) && !/^\/admin(\/|$)/.test(raw);
}

/* THE CHAIN: the gate, the /admin spellings, the route, the frame and policy
 * headers, the cache rules, the owner's tag, the head rewrite - in that order,
 * for every request. onRequest below wraps it. */
async function serve(context) {
  const { request, next } = context;
  // FIRST, before anything is served or rewritten: while the site is
  // signed-in only, nothing below this line runs for a visitor without a
  // verified sign-in. See functions/_gate.js.
  const shut = await gate(request, context.env);
  // the holding page carries no script of ours, so its policy is enforced
  if (shut) {
    const held = await secure(shut, request, context.env, { holding: true });
    // the gate's card and landing page are signed out: the tag goes
    try { return await withOwner(held, request, context.env); } catch (e) { return held; }
  }
  // after the gate, so a visitor without a sign-in still meets the gate first
  if (disguisedPath(request)) {
    return new Response("Not found", { status: 404, headers: {
      "content-type": "text/plain; charset=utf-8", "cache-control": "no-store",
      "x-robots-tag": "noindex" } });
  }
  // secure() decodes the path itself: Pages serves /%61lerts as /alerts, so a
  // lookup on the raw path left that spelling framable (2026-10-08)
  let res = await secure(await themeSignin(await next(), request), request, context.env);
  let path = new URL(request.url).pathname;
  try { path = decodeURIComponent(path); } catch { /* malformed: as sent */ }
  const keep = request.method === "GET" && res.status === 200
    && CACHE_RULES.find(([rx]) => rx.test(path));
  if (keep) {
    res = new Response(res.body, res);
    res.headers.set("Cache-Control", keep[1]);
  }
  const type = res.headers.get("content-type") || "";
  if (res.status === 304 && pageLike(pathOf(request))) {
    try { return await withOwner(res, request, context.env); } catch (e) { return res; }
  }
  if (!type.includes("text/html")) return res;
  try { res = await withOwner(res, request, context.env); }
  catch (e) { /* a missing tag costs the page nothing: the board waits for /api/saved instead */ }

  let meta = null;
  try { meta = await describe(request, context.env); }
  catch { meta = null; }          // a head-tag rewrite must never cost a page
  if (!meta) return res;

  let rw = new HTMLRewriter()
    .on("title", new Title(meta))
    .on("head", new Head(meta));
  if (meta.ld) rw = rw.on("head", new Ld(meta.ld));
  return rw.transform(res);
}

/* THE OLD NAME SENDS EVERYONE TO THE NEW ONE (owner, 2026-12-14: "Redirect
 * it to sledjobs.com and lock its mail records now"). solesourcejobs.com and
 * its www are still attached to this Pages project, so they answered as the
 * site under a name that is going to a separate federal board, the www's
 * sign-in looped (DEPLOY.md §2b), and once the boards open they would serve
 * the whole board. Every request on either goes to the same path and query
 * on SITE, before the gate or anything else runs: a link in an alert mailed
 * before the move (/alerts?t=...) still opens, now on the address whose
 * sign-in cookie the site reads. 301 for a read; 308 for anything else,
 * which keeps the method and the body, so a mail client's one-click
 * unsubscribe POST stays a POST. The target is always SITE, never the old
 * name, so nothing loops, and the Location is absolute, so no spelling of
 * the path can move it to another host. no-store, so no browser keeps the
 * redirect past the day the federal board takes the name.
 *
 * www.sledjobs.com TOO (2026-12-14, the launch review): it is a Pages custom
 * domain on this project, so it served the whole site under a second name:
 * a page there never sees the apex's host-only sign-in cookie (the sign-in
 * pages already send a person to SITE), and once the boards open a search
 * engine would find every page twice. It
 * gets the same answer, to the apex SITE, which is not in this set, so
 * nothing loops. */
const MOVED_HOSTS = new Set([OLD_DOMAIN, `www.${OLD_DOMAIN}`, `www.${DOMAIN}`]);
export function movedHost(request) {
  const url = new URL(request.url);
  if (!MOVED_HOSTS.has(url.hostname)) return null;
  const reading = request.method === "GET" || request.method === "HEAD";
  return new Response(null, { status: reading ? 301 : 308, headers: {
    "location": SITE + url.pathname + url.search, "cache-control": "no-store" } });
}

/* THE pages.dev ALIAS IS NEVER INDEXED (2026-12-14). It serves the same site
 * as sledjobs.com, so once the boards open a search engine would find every
 * page twice. noindex rather than a redirect: the same suffix carries the
 * per-deployment and branch preview addresses (<hash>.<project>.pages.dev),
 * which are how a build is looked at before it is live, and a redirect would
 * send each of them to production instead. Canonicals already name SITE. */
export function unlisted(res, request) {
  if (!new URL(request.url).hostname.endsWith(".pages.dev")) return res;
  const out = new Response(res.status === 304 || res.status === 204 ? null : res.body, res);
  out.headers.set("X-Robots-Tag", "noindex");
  return out;
}

/* VISITOR COUNTS, Cloudflare Web Analytics (owner, 2026-12-11: "Cloudflare
 * Web Analytics (free, no cookies)"). Off until the owner sets the site's
 * beacon token as CF_BEACON_TOKEN (Pages → Settings → Variables): with it
 * unset, or not the 32 hex characters Cloudflare issues, nothing is added
 * and every page is byte for byte what it was. With it set, the beacon goes
 * at the end of the body of a 200 HTML page read with GET - and only where
 * that page's OWN policy names the beacon's host (scripts/csp.py COUNTED:
 * the board, the company, state and conference pages, the front page and
 * the 404). The alerts, claim, sign-in, admin and beta pages' policies do
 * not, nor Job Hunter's sign-in hand-off (/oidc/, its own kind since
 * 2026-12-14: it carries a one-time code), so they never carry it, and the
 * gate's sign-in card is a 403. The
 * token is a public site key, not a secret: it is in every counted page.
 *
 * WHY A SNIPPET AND NOT CLOUDFLARE'S AUTOMATIC SETUP: the edge does copy the
 * response's nonce onto a beacon it injects (DEPLOY.md, 2026-10-14), but it
 * injected one on the signed-in board and none on the signed-out /, /signin
 * or /alerts (the go-live audit's probes), and it would choose the pages
 * itself, the alerts page included. Here the policy chooses. Automatic setup
 * must be off once the token is set, or a page is counted twice. */
export const BEACON = "https://static.cloudflareinsights.com/beacon.min.js";
export function counted(res, request, env) {
  const token = String((env && env.CF_BEACON_TOKEN) || "").trim();
  if (!/^[0-9a-f]{32}$/i.test(token) || request.method !== "GET" || res.status !== 200
      || !(res.headers.get("content-type") || "").includes("text/html")) return res;
  const script = (res.headers.get("content-security-policy") || "").split(";")
    .map((d) => d.trim().split(/\s+/)).find((d) => d[0].toLowerCase() === "script-src") || [];
  if (!script.includes(new URL(BEACON).origin)) return res;
  const tag = `<script defer src="${BEACON}" data-cf-beacon='{"token": "${token}"}'></script>`;
  return new HTMLRewriter().on("body", { element(el) { el.append(tag, { html: true }); } }).transform(res);
}

/* THE OUTERMOST LAYER. Everything above is the chain; this is what the browser
 * gets. For ONE request it says what the chain cannot say for itself: a GET of
 * /api/saved is the Job Hunter page's to read (functions/_cors.js). The
 * permission is put on the answer HERE and not in the route, because the gate
 * runs before the route and answers a signed-out, expired or unreadable sign-in
 * itself - a 403 or 503 the route never sees, and the one answer the page has
 * to be able to read to say "sign in on SLED JOBS". An answer with no
 * permission reaches the page as a failed fetch, the same as being offline.
 * So the gate's refusal, the route's 200, 403, 501 and 503, and the 503 below
 * all pass through withCors, and nothing that adds a header on the way out can
 * get past it (it removes every Access-Control-* header before it says its own).
 *
 * A THROW IS AN ANSWER TOO. Anything in the chain that throws for this request
 * would be the platform's own error page, with no permission on it, and the
 * page would read it as the Mac being offline. It becomes the route's own
 * "unavailable" 503, with the permission. Every other request is untouched: a
 * throw there is still the platform's to answer, and no header is added. */
export async function onRequest(context) {
  const { request } = context;
  // the old name (and www) first: nothing is served there, so nothing below runs
  const moved = movedHost(request);
  if (moved) return moved;
  if (!readsSaved(request)) return unlisted(counted(await serve(context), request, context.env), request);
  try {
    return unlisted(withCors(await serve(context), request), request);
  } catch (e) {
    return withCors(json({ error: "unavailable" }, 503), request);
  }
}
