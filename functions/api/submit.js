/* Public "add a company" endpoint, for people without a GitHub account.
 *
 * It does not write to the dataset. It opens an ISSUE, which is the front
 * door the add-company workflow already watches: a bot reads the company's
 * own site to check it sells to state and local government or schools, then
 * derives the name, sector, category and job board itself and opens a pull
 * request, and a person merges it. A submission is a suggestion, not a fact
 * and not a claim to own the company, whether it arrives from a GitHub user
 * or from this form.
 *
 * The only thing trusted out of this request is the URL, and only as far as
 * "is this shaped like a link" - the workflow re-derives everything from the
 * page itself.
 *
 * ONLY THE WEBSITE GOES PUBLIC (legal check, 2026-11-22). The issue is on a
 * PUBLIC repository, and until then it carried whatever the visitor typed,
 * while the form said "nothing you send goes live on its own" (issue #18
 * holds one visitor's words). Now the issue body is the website address
 * (publicSite: no query, no fragment) and fixed lines, and what the visitor
 * typed is kept in this site's KV under submitnote:<issue number> for
 * NOTE_DAYS, where nothing public reads it: no endpoint lists that prefix,
 * the workflow holds no Cloudflare secret, and the owner reads it with
 * scripts/private_notes.py.
 *
 * Setup (one time, and optional): create a fine-grained GitHub token with
 * Issues:write on this one repository, and add it to the Cloudflare Pages
 * project as an encrypted variable named GITHUB_SUBMIT_TOKEN. Without it this
 * endpoint reports that it is not configured and the site falls back to the
 * GitHub issue form, so the feature works either way.
 */
import { DOMAIN } from "../_brand.js";
import { underDailyCap } from "../_mail.js";

const REPO = "westjw/govtech-dock";
const MAX_CONTEXT = 1200;
/* How long the visitor's own words are kept. The form says this number. */
export const NOTE_DAYS = 90;
/* THE PUBLIC ISSUE, WHOLE: the website and this line, nothing the visitor
 * wrote. check_what_people_type_stays_out_of_the_public_repo holds it. */
export const ISSUE_FOOTER =
  `---\nSubmitted from the public form on ${DOMAIN}. ` +
  `Only the website is posted here. The bot checks the company's own site ` +
  `before it proposes anything, and a person reviews the pull request.`;
/* ...and, when the visitor wrote a note, this line too: fixed words, none of
 * theirs, so whoever handles the issue knows to read it privately
 * (scripts/private_notes.py --issue N). It says only that a note came,
 * which is true when the issue is opened, whatever the store does next. */
export const NOTE_LINE = "A note came with this suggestion. It is not posted here.";
/* THE WEBSITE, AND ONLY THE WEBSITE (blind review, 2026-11-24). `url.href`
 * went on the public issue whole, so a link pasted from a marketing email or
 * a signed-in page carried the person in its query (email=, mkt_tok,
 * _hsenc), and anything typed after "#" rode along with it. What is posted,
 * kept and handed to the bot is the scheme, the host and a plain path: no
 * query, no fragment, and a path that is anything but plain words (an
 * escape, an "@", more than PATH_MAX characters) becomes "/". A company's
 * own section is a plain path and is kept: /public-safety/ and
 * /en-us/gateway.page are two of the 66 such websites on the board. */
const PATH_MAX = 100;
const PLAIN_PATH = /^(\/[A-Za-z0-9._~-]*)+$/;
export function publicSite(u) {
  const p = u.pathname || "/";
  return u.origin + (p.length <= PATH_MAX && PLAIN_PATH.test(p) ? p : "/");
}
/* EVERY SUBMISSION OPENS A PUBLIC ISSUE AND STARTS A WORKFLOW (review,
 * 2026-10-28), so this endpoint is capped like its siblings: per caller a
 * day (the IP-day key every cap in functions/ uses), and for everyone a day,
 * because a caller with many addresses is still one flood. Until then a
 * script could open unlimited issues on the public repo under the bot's
 * token, each one running add-company.yml. */
const SUBMITS_PER_CALLER = 5;
const SUBMITS_PER_DAY = 40;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });

/* Submitted text is kept for the owner, never rendered on GitHub. Cap it,
 * drop control characters, and still defuse @mentions, so a note pasted on
 * by hand later cannot ping a person or a team. */
function clean(text) {
  return String(text || "")
    .slice(0, MAX_CONTEXT)
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "")
    .replace(/@([A-Za-z0-9-])/g, "@\u200b$1")
    .trim();
}

function validUrl(raw) {
  let u;
  try {
    u = new URL(String(raw || "").trim());
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  // A hostname with a dot and no credentials. Keeps out localhost, IPs with
  // embedded auth, and the javascript: family that never reaches here anyway.
  if (!u.hostname.includes(".") || u.username || u.password) return null;
  return u;
}

const siteKey = () => "cap:submitday:" + new Date().toISOString().slice(0, 10);

export async function onRequestPost({ request, env }) {
  // JSON only: a text/plain POST is a "simple" request a page on any site can
  // send without a preflight. The MEDIA TYPE is what counts, not a substring:
  // "text/plain;application/json" is still text/plain to a browser, and went
  // through a substring test (blind review, 2026-10-28).
  const type = (request.headers.get("content-type") || "").split(";")[0].trim().toLowerCase();
  if (type !== "application/json")
    return json({ error: "send JSON" }, 415);
  let body;
  try {
    body = await request.json();
  } catch {
    return json({ error: "send JSON" }, 400);
  }

  // Honeypot: a field hidden from people and irresistible to form bots. A
  // filled one is silently accepted so the bot does not learn to try again.
  if (body.company_fax) return json({ ok: true, queued: true });

  const url = validUrl(body.website);
  if (!url) {
    return json({ error: "That does not look like a company website. Include https://" }, 400);
  }
  const context = clean(body.context);
  const site = publicSite(url);

  const token = env.GITHUB_SUBMIT_TOKEN;
  // The website and the fixed lines. NOT the context: see the head comment.
  const issueBody = `${site}\n\n${ISSUE_FOOTER}` + (context ? `\n${NOTE_LINE}` : "");

  if (!token || !env.ALERTS) {
    // Not configured yet - no token, or no store to hold the daily caps in,
    // which is not configured either. Say so plainly and hand back the
    // manual route rather than pretending the submission landed somewhere.
    return json(
      {
        error: "not_configured",
        fallback: `https://github.com/${REPO}/issues/new?template=add-company.yml`,
      },
      501
    );
  }

  // THE SITE'S DAY IS READ FIRST AND WRITES NOTHING WHEN FULL, so a refused
  // attempt costs no KV write (the namespace's 1,000 a day are shared with
  // alerts and claims), and the visitor is told it is the form's day that is
  // full, not theirs.
  const fallback = `https://github.com/${REPO}/issues/new?template=add-company.yml`;
  const today = Number((await env.ALERTS.get(siteKey())) || 0);
  if (today >= SUBMITS_PER_DAY)
    return json({ error: "too_many",
                  message: "The form has taken all the submissions it can today. " +
                           "Try again tomorrow.",
                  fallback }, 429);
  if (!(await underDailyCap(env, request, "submit", SUBMITS_PER_CALLER)))
    return json({ error: "too_many",
                  message: "That is enough submissions from here today. Try again tomorrow.",
                  fallback }, 429);
  await env.ALERTS.put(siteKey(), String(today + 1), { expirationTtl: 60 * 60 * 26 });

  const res = await fetch(`https://api.github.com/repos/${REPO}/issues`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${token}`,
      accept: "application/vnd.github+json",
      "content-type": "application/json",
      "user-agent": "solesource-submit",
    },
    body: JSON.stringify({
      title: `Add: ${url.hostname.replace(/^www\./, "")}`,
      body: issueBody,
      labels: ["add-company"],
    }),
  });

  if (!res.ok) {
    // Never surface GitHub's response: it can carry rate-limit detail and the
    // token's own scopes back to an anonymous caller.
    return json(
      {
        error: "GitHub would not accept the submission just now.",
        fallback: `https://github.com/${REPO}/issues/new?template=add-company.yml`,
      },
      502
    );
  }
  const issue = await res.json();
  // THE VISITOR'S WORDS, PRIVATELY, keyed by the issue they belong to and
  // gone after NOTE_DAYS. Written only once the issue exists, so a note
  // never outlives a submission that did not happen. A failed write loses
  // the note and nothing else: the submission stands and says so.
  let kept = false;
  if (context && Number.isInteger(issue.number)) {
    try {
      await env.ALERTS.put(`submitnote:${issue.number}`,
        JSON.stringify({ website: site, note: context,
                         at: new Date().toISOString() }),
        { expirationTtl: 60 * 60 * 24 * NOTE_DAYS });
      kept = true;
    } catch { kept = false; }
  }
  return json({ ok: true, number: issue.number, url: issue.html_url,
                note_kept: context ? kept : null });
}

export const onRequestGet = () => json({ error: "POST a JSON body" }, 405);
