/* REDEEMING A JOB HUNTER BETA CODE.
 *
 * The owner mints codes with scripts/beta_codes.py and hands them to people
 * he has met. This is where one is typed in. It writes a redemption record
 * and nothing else.
 *
 * WHAT THIS IS NOT, AND THE COMMENT IS LOAD-BEARING: it is not auth. A code
 * is a BEARER token - whoever holds the string holds the code, including
 * anyone it was forwarded to - and the reply here gates a PAGE, not data.
 * Nobody's resume, fact bank or employment history is behind it. Job Hunter
 * has been live at hunter.<domain> since 2026-10-14, with a per-request owner,
 * and this file does NOT stand in front of it: Cloudflare Access does (its
 * "Beta users" policy), signing in with SLED JOBS since 2026-11-23, and the
 * board hands Access a code only for the Users board's `hunter` or `owner`
 * role (functions/oidc/authorize.js). A redemption here admits nobody.
 *
 * THE REDEMPTION IS A CONSENT RECORD. SPEC-jobhunter.md (2026-09-18) says a
 * consent record, a right-to-delete path and a retention period must exist
 * before a real person is onboarded. This writes the first: which code, when,
 * and the exact version of the words they were shown. A redemption admits
 * somebody to a LIST; Job Hunter's own door is Access (above).
 *
 * THE WORDS ARE SHOWN BEFORE THE YES (review, 2026-11-24). Until then /beta/
 * showed only a code box, this stored CONSENT as agreed, and the page printed
 * the words for the first time after the click - a record of assent to words
 * nobody had seen. Now GET /api/beta with no code answers the current words,
 * the page shows them above the button ("Agree and redeem"), and the POST
 * carries the version it showed. Any other version, or none, is refused
 * before anything is read or written, with the current words, so the page
 * can show them and ask again: a stored version is always the one shown.
 *
 * NO ADDRESS IS ASKED FOR OR STORED. A beta list is not a reason to start a
 * contact database, and the owner already knows who he handed a code to -
 * that is what the note on the minted code is for.
 */
import { json, callerKey } from "../_mail.js";
import { SITE, CONTACT } from "../_brand.js";

/* The words a redeemer agrees to, versioned. Stored WITH the redemption so a
 * consent record says what was consented to, rather than pointing at a page
 * that has since been edited - which is a record of nothing.
 *
 * VERSION 2026-09-23 SAID JOB HUNTER WAS NOT RUNNING (legal check,
 * 2026-11-22): "It is not running yet ... Nothing you send is processed until
 * you are told, in writing". Job Hunter has been live since 2026-10-14, so
 * every redemption since then recorded a promise the service did not keep.
 * Version 2026-11-24 says what happens now and points at the Job Hunter
 * section of the privacy policy, which says the rest. THE OLD WORDS STAY
 * HERE EXACTLY AS THEY WERE SHOWN, and no stored record is rewritten: a
 * redemption made under 2026-09-23 carries that text and that version, and
 * is read as what it was - a yes to those words, not to these. The /beta/
 * page tells such a person the old words are out of date. Add a version;
 * never edit one (selftest pins 2026-09-23 word for word). */
export const CONSENTS = {
  "2026-09-23": "Job Hunter is a closed beta. It is not running yet: redeeming a code "
      + "puts you on the list and the owner will be in touch before anything "
      + "of yours is collected. Nothing you send is processed until you are "
      + "told, in writing, what is kept and how to have it deleted.",
  "2026-11-24": "Job Hunter is a closed beta, running since 14 October 2026. Redeeming a "
      + "code puts you on the beta list; it does not open Job Hunter by itself: the "
      + "owner gives you access. Once you use it, what you upload and type is kept "
      + "on the owner's computer and in its backups, and each posting you score is sent "
      + "to Anthropic's Claude with what the task needs about you: your confirmed facts, "
      + "some profile answers and, when you ask for a tailored resume, your resume's lines. "
      + "What is kept, where every copy "
      + "is, who receives what and how to have it deleted are in the Job Hunter "
      + `section of the privacy policy: ${SITE}/privacy#job-hunter. To have your data `
      + `deleted, write to ${CONTACT}.`,
};
export const CONSENT = { version: "2026-11-24", text: CONSENTS["2026-11-24"] };

const SHAPE = /^JH-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$/;
/* Redemption attempts one caller may make in a day. A person types their
 * code once, or a few times with typos. */
const GUESS_CAP = 20;

export async function onRequestPost({ request, env }) {
  if (!env.ALERTS) return json({ error: "not_configured" }, 501);
  let body = {};
  try { body = await request.json(); } catch (e) { return json({ error: "bad_body" }, 400); }

  /* Uppercased and trimmed before the shape test: a code is read off a screen
   * and typed by somebody else, and "jh-w60a-n8z9 " is the same code. */
  const code = String(body.code || "").trim().toUpperCase();
  if (!SHAPE.test(code)) return json({ error: "bad_code" }, 400);

  /* ONLY A YES TO THE WORDS ON THE PAGE. The version the page showed must be
   * the current one; otherwise nothing is spent, read or stored, and the
   * answer carries the words to show (see THE WORDS ARE SHOWN, above). */
  if (body.consent_version !== CONSENT.version) {
    return json({ ok: false, why: "consent_not_shown", consent: CONSENT });
  }

  /* A DAY CAP ON GUESSES, PER CALLER. 40 bits is not a guessable space, but
   * a door with no cap invites somebody to find out. This was ONE counter for
   * everybody: 501 guesses from one script locked redemption for every person
   * holding a real code, and each guess spent a write of the free plan's
   * 1,000 a day that alerts and claims share (launch audit, 2026-10-06). Per
   * caller, a script spends GUESS_CAP writes and then nothing; a refusal past
   * the cap writes nothing at all. */
  const tryKey = "betatry:" + (await callerKey(request));
  const tries = Number((await env.ALERTS.get(tryKey)) || 0);
  if (tries >= GUESS_CAP) return json({ error: "too_many" }, 429);
  await env.ALERTS.put(tryKey, String(tries + 1), { expirationTtl: 60 * 60 * 26 });

  const live = JSON.parse((await env.ALERTS.get("beta:codes")) || "{}");
  if (!live[code]) return json({ ok: false, why: "not_a_code" });

  /* ONE CODE, ONE PERSON, and the second person is TOLD rather than silently
   * let in beside the first. A shared code cannot be revoked for one holder,
   * which is the whole reason beta_codes.py mints one per person. */
  const key = "betaredeem:" + code;
  const already = await env.ALERTS.get(key);
  if (already) {
    const rec = JSON.parse(already);
    return json({ ok: false, why: "already_redeemed", on: rec.on });
  }
  const rec = {
    code,
    on: new Date().toISOString().slice(0, 10),
    at: new Date().toISOString(),
    consent_version: CONSENT.version,
    consent_text: CONSENT.text,
  };
  await env.ALERTS.put(key, JSON.stringify(rec));
  return json({ ok: true, on: rec.on, consent: CONSENT });
}

/* With no code: the words a redemption agrees to, which /beta/ shows above
 * its button before anybody redeems. They name no person and read nothing.
 *
 * With a code: whether it is live and unredeemed, so the page can tell
 * somebody their code is spent without making them type it twice.
 * Deliberately answers the same shape for "never minted" and "revoked": this
 * endpoint must not become a way to find out which codes exist. */
export async function onRequestGet({ request, env }) {
  const q = new URL(request.url).searchParams;
  if (!q.has("code")) return json({ consent: CONSENT });
  if (!env.ALERTS) return json({ error: "not_configured" }, 501);
  const code = String(q.get("code") || "")
    .trim().toUpperCase();
  if (!SHAPE.test(code)) return json({ error: "bad_code" }, 400);
  const live = JSON.parse((await env.ALERTS.get("beta:codes")) || "{}");
  const redeemed = await env.ALERTS.get("betaredeem:" + code);
  return json({ known: !!live[code], redeemed: !!redeemed });
}
