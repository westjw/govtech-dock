/* Claiming a company page.
 *
 * WHAT A CLAIM IS. Somebody at the company proves they can read mail at the
 * company's own domain, and in exchange the page says so and they can send
 * us corrections. That is the whole of it. There is no account, no password
 * and no login: the subscription token IS the identity, exactly as alerts.js
 * decided, and this project should never grow a password store.
 *
 * WHAT A CLAIM IS NOT. It is not edit access to the map. Everything a
 * claimant sends is a PROPOSAL that lands in the admin queue beside the
 * evidence, and a person accepts it - the same deal an outside submission
 * gets, for the same reason: the cost of a wrong fact on a public market map
 * is paid by everyone reading it. A company that could rewrite its own entry
 * unreviewed would be a company that could rewrite its competitors' context.
 *
 * THREE THINGS A CLAIMANT MAY NEVER TOUCH, and they are refused here rather
 * than filtered later:
 *   - competitors. Who a buyer shortlists against you is not yours to edit,
 *     and a market map where vendors curate their own rivals is worthless.
 *   - their category. They may REQUEST one; the taxonomy belongs to the
 *     board, because a company filing itself into a busier shelf is the
 *     oldest trick in directory listings.
 *   - anything about another company.
 *
 * PHASE 1 IS AN EXACT DOMAIN MATCH. jane@acme.com claims acme.com and
 * nothing else. Subsidiaries, a mail domain that differs from the website,
 * and acquired brands are all real and all judgment calls, so they get a
 * link that files a submission for a person rather than a rule that guesses.
 */
import { json, mintToken, emailKey, underDailyCap, validEmail, cleanToken, send, button, shell, mailFooterText,
         SITE, NAME } from "../_mail.js";

/* Addresses that prove nothing. A gmail address is not evidence of working
 * anywhere, and a site builder's domain is shared by everyone on it. */
const FREE_MAIL = new Set([
  "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
  "yahoo.com", "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com",
  "proton.me", "protonmail.com", "pm.me", "gmx.com", "mail.com", "zoho.com",
  "hey.com", "fastmail.com", "msn.com", "comcast.net", "verizon.net",
]);
/* JavaScript HAS NO /x FLAG. This was first written multi-line with one,
 * which `node --check` accepts and `import` does not - the module failed to
 * load at all. Kept on one line, and the guard imports rather than checks. */
const PLATFORM = /(^|\.)(wixsite|squarespace|weebly|godaddysites|sites\.google|wordpress|blogspot|myshopify|webflow\.io|netlify\.app|vercel\.app|github\.io|linkedin|facebook)\./;

/* What a claimant may send. `competitors` is deliberately absent and is
 * refused BY NAME below, because a silent drop would let somebody believe
 * they had edited it. */
const KINDS = new Set(["description", "profile", "logo", "job", "category",
                       "contact"]);
/* What a VERIFIED claimant changes without anybody reading it first. The
 * other kinds stay a queue whatever their standing: `category` is a request
 * by design, and `contact` is a message to a person, so "self-serve" would
 * mean nothing for either. */
const SELF_SERVE = new Set(["description", "profile", "logo", "job"]);

const CAP = { description: 300, profile: 1600, note: 600, title: 120, location: 90 };
const MAX_PER_COMPANY = 3;          // three people at one company is a team
const MAIL_PER_DAY = 5;             // per company, so a claim page is not a mailer
const CLAIMS_PER_CALLER = 5;        // per caller across every company, same reason
const COOLDOWN_MS = 60 * 60 * 1000; // per address

const today = () => new Date().toISOString().slice(0, 10);

/* The registrable name, well enough for a comparison against a host we
 * published ourselves. Not a public-suffix list: this only ever compares two
 * strings that both came from the same place, and a wrong answer refuses a
 * claim rather than granting one. */
function registrable(host) {
  const h = String(host || "").toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
  if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(h)) return "";
  const p = h.split(".");
  if (p.length <= 2) return h;
  // co.uk, com.au, org.nz and friends
  if (/^(co|com|org|net|gov|ac|edu)\.[a-z]{2}$/.test(p.slice(-2).join("."))) {
    return p.slice(-3).join(".");
  }
  return p.slice(-2).join(".");
}

const mask = (e) => {
  const [u, d] = String(e || "").split("@");
  if (!u || !d) return "";
  return (u.length <= 2 ? u[0] + "*" : u.slice(0, 2) + "*".repeat(Math.min(6, u.length - 2)))
    + "@" + d;
};

const clip = (v, n) => String(v == null ? "" : v).trim().slice(0, n);

/* WHICH CLAIMS THE OWNER HAS LET THROUGH, read from the site we published
 * rather than from anything this Worker holds. Same direction as
 * companyFrom: the repo decides, the edge reads.
 *
 * THIS IS A MESSAGE, NOT A PERMISSION. What it changes is the sentence the
 * claimant gets back. Whether the edit actually lands unreviewed is decided
 * on the repo's side, in sync_claims, from the employer log - so a bug here,
 * or a stale edge cache, cannot hand anybody write access to the map. It can
 * only tell somebody the wrong thing about how long their edit will take. */
/* Our own static files, read through env.ASSETS when the runtime has it: a
 * fetch() of our public url carries no sign-in, so while the site is
 * signed-in only (functions/_gate.js) it is refused. */
function asset(request, env, path) {
  const url = new URL(path, request.url);
  return (env && env.ASSETS) ? env.ASSETS.fetch(url) : fetch(url);
}

async function verifiedTails(request, env, id) {
  try {
    const res = await asset(request, env, "/meta-claims.json");
    if (!res.ok) return [];
    const all = await res.json();
    const v = (all.verified || {})[id];
    return Array.isArray(v) ? v : [];
  } catch (e) {
    return [];      // unverified is the safe answer: it promises a review
  }
}

async function companyFrom(request, env, id) {
  const res = await asset(request, env, "/meta-companies.json");
  if (!res.ok) return null;
  const all = await res.json();
  const c = (all.companies || {})[id];
  // `page`: whether the company has a static page of its own (/c/<id>).
  // 837 do not, and a link there is the 404 page (launch audit 2).
  return c ? { id, name: c.n, host: c.w || "", sector: c.s, page: !!c.p } : null;
}

/* --- read: what this token is ------------------------------------------- */

export async function onRequestGet({ request, env }) {
  if (!env.ALERTS) return json({ error: "not_configured" }, 501);
  const url = new URL(request.url);
  const token = cleanToken(url.searchParams.get("t"));
  if (!token) return json({ error: "bad_token" }, 400);
  const raw = await env.ALERTS.get("claim:" + token);
  if (!raw) return json({ error: "bad_token" }, 400);
  const rec = JSON.parse(raw);
  /* THREE STANDINGS, NOT TWO, and the page has to be able to tell them
   * apart: unconfirmed (read the mail), confirmed (send it, a person reads
   * it), verified (it goes live). Collapsing the last two is how somebody
   * comes to believe an edit is live when it is sitting in a queue. */
  const ok = (await verifiedTails(request, env, rec.company_id))
    .includes(token.slice(-6));
  // whether /c/<id> is built: the portal's "see the public page" opened the
  // 404 for 837 companies without one (launch audit 3, 2026-10-09)
  const co = await companyFrom(request, env, rec.company_id);
  return json({
    ok: true,
    company_id: rec.company_id,
    name: rec.name,
    page: !!(co && co.page),
    email: mask(rec.email),              // never the address itself
    confirmed: !!rec.confirmed,
    verified: ok,
    created: rec.created,
    may_edit: ["description", "profile", "logo", "job", "contact"],
    goes_live_without_review: ok ? [...SELF_SERVE] : [],
    may_request: ["category"],
    may_not_edit: ["competitors"],
    proposals: rec.proposals || 0,
  });
}

/* --- write -------------------------------------------------------------- */

export async function onRequestPost({ request, env }) {
  if (!env.ALERTS) return json({ error: "not_configured" }, 501);
  let body;
  try {
    body = await request.json();
  } catch (e) {
    return json({ error: "send JSON" }, 400);
  }
  const action = String(body.action || "");
  if (action === "claim") return startClaim(body, env, request);
  if (action === "confirm") return confirmClaim(body, env);
  if (action === "propose") return propose(body, env, request);
  if (action === "release") return release(body, env);
  return json({ error: "unknown action" }, 400);
}

async function startClaim(body, env, request) {
  const id = String(body.company_id || "").trim().toLowerCase();
  const email = validEmail(body.email);
  if (!/^[a-z0-9][a-z0-9-]{0,80}$/.test(id)) return json({ error: "bad company" }, 400);
  if (!email) return json({ error: "That does not look like an email address." }, 400);

  const co = await companyFrom(request, env, id);
  if (!co) return json({ error: "We do not have that company on file." }, 404);
  if (!co.host) {
    return json({
      error: "no_website",
      message: `We have no website on file for ${co.name}, so there is no domain to `
             + `check an address against. Send us the website first and we will `
             + `come back to this.`,
    }, 400);
  }

  const dom = registrable(email.split("@")[1]);
  const want = registrable(co.host);
  if (FREE_MAIL.has(dom) || PLATFORM.test("." + dom + ".")) {
    return json({
      error: "not_a_company_address",
      message: `A ${dom} address does not show you work at ${co.name}. `
             + `Use an address at ${want}.`,
    }, 400);
  }
  /* THE MISMATCH REPLY NAMES THE DOMAIN, and that is deliberate. It is a
   * public fact about a public website, printed on the company's own page.
   * Every OTHER outcome answers identically, so this endpoint never becomes
   * an oracle for "does this person have an account here". */
  if (dom !== want) {
    return json({
      error: "wrong_domain",
      message: `Claiming ${co.name} needs an address at ${want}.`,
      // the add-a-company form, opened on the company (?add=1). This was
      // ?tab=submit, a tab the board never had (launch audit 2, 2026-10-09).
      differs: `${SITE}/?co=${encodeURIComponent(id)}&add=1`,
    }, 400);
  }

  // rate limits, per caller, per address and per company. The caller's is
  // first and counts every attempt, so it cannot vary with the address.
  if (!(await underDailyCap(env, request, "claim", CLAIMS_PER_CALLER)))
    return json({ error: "too_many",
                  message: "That is enough claims from here today. Try again tomorrow." },
                429);
  const ek = await emailKey(email);
  const seenRaw = await env.ALERTS.get("claimem:" + ek);
  if (seenRaw) {
    const seen = JSON.parse(seenRaw);
    if (Date.now() - (seen.at || 0) < COOLDOWN_MS) {
      return json({ ok: true, check_your_email: true });   // silent, not an oracle
    }
  }
  const dayKey = `claimrl:${id}:${today()}`;
  const sent = Number((await env.ALERTS.get(dayKey)) || 0);
  if (sent >= MAIL_PER_DAY) return json({ ok: true, check_your_email: true });

  const held = JSON.parse((await env.ALERTS.get("claimco:" + id)) || "[]");
  if (held.length >= MAX_PER_COMPANY) {
    return json({
      error: "already_claimed",
      message: `${co.name} already has the most people we allow on one page. `
             + `Ask one of them to release it, or write to us.`,
    }, 409);
  }

  const token = mintToken();
  const rec = { company_id: id, name: co.name, email, domain: want,
                confirmed: false, created: new Date().toISOString(), proposals: 0 };
  await env.ALERTS.put("claim:" + token, JSON.stringify(rec),
                       { expirationTtl: 60 * 60 * 24 * 30 });
  await env.ALERTS.put("claimem:" + ek, JSON.stringify({ at: Date.now(), token }),
                       { expirationTtl: 60 * 60 * 24 * 2 });
  await env.ALERTS.put(dayKey, String(sent + 1), { expirationTtl: 60 * 60 * 26 });

  const link = `${SITE}/claim?t=${token}`;
  const ok = await send(env, email, `Claim ${co.name} on ${NAME}`,
    `Confirm you can read mail at ${want} to claim ${co.name}: ${link}\n\n`
      + mailFooterText(`You get this because someone asked to claim ${co.name} on ${NAME} with this address.`),
    shell(`Confirm your claim on ${co.name}`,
      `<p style="margin:0 0 14px">Somebody asked to claim <strong>${co.name}</strong>
       on ${NAME} using this address. If that was you, confirm below.</p>
       <p style="margin:0 0 18px">Claiming lets you send corrections to the page and
       post your open roles. A person checks your claim first. After that, your
       description, write-up, logo and roles go onto the page without being
       reviewed; category requests and notes are always read by a person. You can
       hand the claim back at any time.</p>
       ${button(link, "Confirm the claim")}
       <p style="margin:18px 0 0;font-size:13px;color:#556F82">If this was not you,
       ignore this email and nothing happens.</p>`,
      [["Their page", co.page ? `${SITE}/c/${id}` : `${SITE}/?co=${encodeURIComponent(id)}`],
       [NAME, SITE]],
      `You get this because someone asked to claim ${co.name} on ${NAME} with this address.`));
  if (!ok) return json({ error: "We could not send that email just now." }, 502);
  return json({ ok: true, check_your_email: true });
}

async function confirmClaim(body, env) {
  const token = cleanToken(body.token);
  if (!token) return json({ error: "bad_token" }, 400);
  const raw = await env.ALERTS.get("claim:" + token);
  if (!raw) return json({ error: "bad_token" }, 400);
  const rec = JSON.parse(raw);
  if (!rec.confirmed) {
    rec.confirmed = true;
    rec.confirmed_at = new Date().toISOString();
    await env.ALERTS.put("claim:" + token, JSON.stringify(rec));
    const held = JSON.parse((await env.ALERTS.get("claimco:" + rec.company_id)) || "[]");
    if (!held.includes(token)) {
      held.push(token);
      await env.ALERTS.put("claimco:" + rec.company_id, JSON.stringify(held));
    }
  }
  return json({ ok: true, company_id: rec.company_id, name: rec.name });
}

async function propose(body, env, request) {
  const token = cleanToken(body.token);
  if (!token) return json({ error: "bad_token" }, 400);
  const raw = await env.ALERTS.get("claim:" + token);
  if (!raw) return json({ error: "bad_token" }, 400);
  const rec = JSON.parse(raw);
  if (!rec.confirmed) return json({ error: "confirm your email first" }, 403);

  const kind = String(body.kind || "");
  /* REFUSED BY NAME. A silent drop would let somebody believe they had
   * edited their competitors, and believing it is worse than being told no. */
  if (kind === "competitors") {
    return json({
      error: "not_editable",
      message: "Who a buyer shortlists against you is not something a company can "
             + "edit here. If a competitor on your page is wrong, tell us why and "
             + "a person will look at it.",
    }, 400);
  }
  if (!KINDS.has(kind)) return json({ error: "unknown kind" }, 400);

  const p = { kind, at: new Date().toISOString(), by_domain: rec.domain };
  if (kind === "description") {
    p.description = clip(body.description, CAP.description);
    if (p.description.length < 20) return json({ error: "too short" }, 400);
  } else if (kind === "profile") {
    const paras = (Array.isArray(body.paragraphs) ? body.paragraphs : [])
      .map((x) => clip(x, CAP.profile)).filter(Boolean).slice(0, 3);
    if (!paras.length) return json({ error: "write at least one paragraph" }, 400);
    if (paras.join(" ").length > CAP.profile) return json({ error: "too long" }, 400);
    p.paragraphs = paras;
  } else if (kind === "job") {
    p.title = clip(body.title, CAP.title);
    p.location = clip(body.location, CAP.location);
    p.url = clip(body.url, 400);
    if (p.title.length < 3) return json({ error: "a job needs a title" }, 400);
    if (!/^https?:\/\//.test(p.url)) return json({ error: "a job needs a link" }, 400);
    /* ON THEIR OWN DOMAIN OR AN ATS. A claimant linking anywhere else is a
     * claimant advertising somewhere we cannot check is theirs. */
    const h = registrable(new URL(p.url).hostname);
    const atsish = /(greenhouse|lever|ashbyhq|workable|smartrecruiters|bamboohr|myworkdayjobs|icims|rippling|breezy|recruitee|applytojob|paylocity|jobvite|jazzhr)\./.test(new URL(p.url).hostname);
    if (h !== rec.domain && !atsish) {
      return json({
        error: "off_domain",
        message: `Link the posting on ${rec.domain} or on your applicant tracking `
               + `system. We cannot show a job we cannot check is yours.`,
      }, 400);
    }
  } else if (kind === "logo") {
    /* A LINK, NOT AN UPLOAD. This Worker never handles the bytes: the repo
     * fetches them at landing, sniffs the magic numbers and writes the one
     * file (scripts/logos.py). Held here anyway so a claimant hears "no"
     * immediately instead of a week later from a queue - and because a guard
     * that only runs in the repo proves nothing about what reaches KV. */
    p.url = clip(body.url, 400);
    if (!/^https:\/\//i.test(p.url)) {
      return json({ error: "a logo has to come over https from your own site" }, 400);
    }
    let lh = "";
    try { lh = registrable(new URL(p.url).hostname); } catch (e) { lh = ""; }
    if (lh !== rec.domain) {
      return json({
        error: "off_domain",
        message: `Host the logo on ${rec.domain}. We serve it from our own `
               + `pages under your name, so it has to come from you.`,
      }, 400);
    }
    if (/\.svg(\?|#|$)/i.test(p.url)) {
      /* BY NAME, like competitors. Silently taking it and landing nothing
       * would leave somebody believing their vector logo is on the page. */
      return json({
        error: "not_editable",
        message: "We do not take SVG from a claimant. An SVG is a document "
               + "that can carry script, and we serve it from our own origin. "
               + "Send a PNG.",
      }, 400);
    }
  } else if (kind === "category") {
    /* A REQUEST, NOT AN EDIT. The taxonomy belongs to the board: a company
     * filing itself onto a busier shelf is the oldest trick in directory
     * listings, and a shelf is only worth something because a reader
     * browsing it expected to find what is on it. */
    p.wants = clip(body.wants, 120);
    p.why = clip(body.why, CAP.note);
    if (!p.wants) return json({ error: "which category?" }, 400);
    if (p.why.length < 10) {
      return json({ error: "say why it belongs there - a person reads this" }, 400);
    }
  } else if (kind === "contact") {
    p.note = clip(body.note, CAP.note);
    if (p.note.length < 5) return json({ error: "say something" }, 400);
  }

  /* A TIMESTAMP IS NOT A KEY. Three proposals sent in one click - a
   * description, a category request and a job - all landed on the same
   * millisecond and overwrote each other, so two of the three vanished
   * silently. The token tail plus randomness makes the key unique per
   * proposal, and the timestamp stays in front so the listing sorts. */
  /* WHAT WE PROMISE HAS TO BE WHAT HAPPENS. Before the owner's gate existed,
   * every claimant was told "a person reviews every change before it appears"
   * and that was true. For a verified claimant it is no longer true, and a
   * message that says a person is reading is worse than no message: it is a
   * reason to wait for something that is not coming. */
  const live = SELF_SERVE.has(kind)
    && (await verifiedTails(request, env, rec.company_id)).includes(token.slice(-6));
  const key = `claimprop:${rec.company_id}:${Date.now()}:${mintToken().slice(0, 8)}`;
  await env.ALERTS.put(key, JSON.stringify(Object.assign(p, {
    company_id: rec.company_id, token_tail: token.slice(-6),
    /* A HINT, AND THE REPO DOES NOT BELIEVE IT. sync_claims re-derives this
     * from the employer log before landing anything, so this field only ever
     * explains what the claimant was told. Trusting it would make a bug in
     * this endpoint into write access to the board. */
    self_serve_expected: live,
  })), { expirationTtl: 60 * 60 * 24 * 90 });
  rec.proposals = (rec.proposals || 0) + 1;
  await env.ALERTS.put("claim:" + token, JSON.stringify(rec));
  return json({ ok: true, queued: true, kind, goes_live: live,
                message: kind === "category"
                  ? "Sent. A person reads category requests; we will not move a "
                    + "company onto a shelf because it asked."
                  : live
                  ? "Sent. It goes onto your page at the next build - nobody "
                    + "has to read it first."
                  : "Sent. A person reviews every change before it appears." });
}

async function release(body, env) {
  const token = cleanToken(body.token);
  if (!token) return json({ error: "bad_token" }, 400);
  const raw = await env.ALERTS.get("claim:" + token);
  if (!raw) return json({ ok: true });          // already gone
  const rec = JSON.parse(raw);
  const held = JSON.parse((await env.ALERTS.get("claimco:" + rec.company_id)) || "[]");
  const left = held.filter((t) => t !== token);
  await env.ALERTS.put("claimco:" + rec.company_id, JSON.stringify(left));
  /* A TOMBSTONE, BECAUSE THE DELETE BELOW IS INVISIBLE TO THE REPO.
   * sync_claims projects the employer log from the KV records that EXIST, so
   * a record that has been deleted cannot produce an event - and
   * `claim_released` was declared in employer_log with nothing anywhere
   * writing it. The consequences were not theoretical: verified_claims()
   * keeps the tail forever, so the proposals this person already sent (90-day
   * TTL, still in KV) would go on landing unreviewed after they had handed
   * the claim back, and the published meta-claims.json would keep saying they
   * were verified. Written BEFORE the delete: a tombstone that only appears
   * if the delete succeeded is a tombstone that can be lost. */
  await env.ALERTS.put(`claimrel:${rec.company_id}:${token.slice(-6)}`,
    JSON.stringify({ company_id: rec.company_id, domain: rec.domain || "",
                     token_tail: token.slice(-6),
                     at: new Date().toISOString() }),
    { expirationTtl: 60 * 60 * 24 * 400 });
  await env.ALERTS.delete("claim:" + token);
  return json({ ok: true, released: true });
}
