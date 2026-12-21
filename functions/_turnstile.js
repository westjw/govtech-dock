/* THE BOT CHECK ON THE SIGN-IN EMAIL: Cloudflare Turnstile (owner,
 * 2026-12-11: "Upgrade Resend (~$20/month) and add Cloudflare Turnstile
 * (free) to sign-in").
 *
 * WHY. Email is the only way in while Google is off, every sign-in costs an
 * email, and the day's allowance for all of them together is one number
 * (SIGNIN_MAILS_PER_DAY, functions/signin/email.js). fromOurPage lets a
 * request with no Origin through and the address check is a format check,
 * so a script on three networks could spend the whole day's sign-ins on
 * made-up addresses, and their bounces count against the Resend account
 * (launch audit, 2026-12-11). Turnstile is Cloudflare's free check that a
 * person, not a script, pressed the button.
 *
 * OFF UNTIL BOTH VALUES ARE SET: TURNSTILE_SITE_KEY (a plain Pages variable,
 * since it is printed into the page) and TURNSTILE_SECRET (a Pages secret).
 * With either one missing nothing changes at all: no widget, no script, no
 * check, the same policy and the same referrer policy as before. Both or
 * neither, never one: a secret with no widget would refuse every sign-in,
 * and a widget with no secret would ask people to wait for a check nothing
 * reads.
 *
 * ON, IT FAILS CLOSED. No token, a token Siteverify does not pass, a token
 * made for another action or on another host, or Siteverify not answering
 * in time: the email is refused with a plain sentence, and nothing is sent,
 * no allowance is read or spent and no cookie is set. Siteverify is asked
 * server to server by the Function that sends the email, never by the
 * browser, so the token is checked where it cannot be skipped.
 *
 * WHAT THE PAGE GETS. The widget and Cloudflare's script, inside the email
 * form on /signin and on the gate's sign-in card, which otherwise run no
 * script at all. So while it is on:
 *   - their policies (scripts/csp.py "signin" and "holding") gain exactly
 *     two entries, the script from challenges.cloudflare.com and its frame
 *     (withTurnstile, applied in functions/_csp.js); nothing else may run;
 *   - the sign-in pages' Referrer-Policy is strict-origin-when-cross-origin
 *     instead of same-origin (REFERRER below). The widget's frame is on
 *     Cloudflare's host and checks the page's host against the widget's
 *     hostname list; under same-origin a browser tells a cross-site frame
 *     nothing about the page it sits on. The wider policy tells another
 *     site the origin alone (https://sledjobs.com/), never the path or the
 *     `to` a sign-in page carries, and a same-origin POST still carries a
 *     real Origin, which fromOurPage needs. The gate's card sets no policy
 *     of its own, so it already has the browser's default, which is this.
 * The widget needs JavaScript; with it switched off a person cannot pass the
 * check, and the refusal says so.
 */
import { esc } from "./_card.js";

export const ORIGIN = "https://challenges.cloudflare.com";
export const SITEVERIFY = `${ORIGIN}/turnstile/v0/siteverify`;
export const SCRIPT = `${ORIGIN}/turnstile/v0/api.js`;
/* The action the widget names and Siteverify hands back: a token made for
 * anything else is not a sign-in's. */
export const ACTION = "signin";
/* The field the widget adds to the form it sits in. */
export const FIELD = "cf-turnstile-response";
/* Cloudflare's own limit on a token's length. */
export const MAX_TOKEN = 2048;
/* How long Siteverify may take before the sign-in is refused as "could not
 * check just now": an answer that never comes must not hold the page. */
export const WAIT_MS = 10000;
/* The sign-in pages' referrer policy while the check is on (see above). */
export const REFERRER = "strict-origin-when-cross-origin";
/* The kinds of page (scripts/csp.py) that carry the email form. */
export const KINDS = new Set(["signin", "holding"]);

const value = (v) => (typeof v === "string" ? v.trim() : "");

/* The site key when the check is on (both values set), else "". */
export function siteKey(env) {
  const key = value(env && env.TURNSTILE_SITE_KEY);
  return key && value(env && env.TURNSTILE_SECRET) ? key : "";
}

/* The widget and Cloudflare's script, for inside the email form, drawn in
 * the page's theme ("" when the check is off). The script is Cloudflare's
 * implicit rendering: it finds the div, draws the widget in a frame, and
 * puts the token into the form as FIELD when the check has passed. */
export const DARK = '<div class="cf-turnstile" data-theme="dark"';
export const LIGHT = '<div class="cf-turnstile" data-theme="light"';
export function widget(key, theme = "dark") {
  if (!key) return "";
  return `${theme === "light" ? LIGHT : DARK} data-action="${ACTION}" data-sitekey="${esc(key)}" style="min-height:65px"></div>
<script src="${SCRIPT}" async defer></script>
`;
}

/* A page policy with the widget's two origins added: its script, and its
 * frame (default-src is 'none', so a frame needs its own entry). */
export function withTurnstile(policy) {
  const parts = String(policy).split(";").map((s) => s.trim()).filter(Boolean);
  let framed = false;
  const out = parts.map((d) => {
    const name = d.split(/\s+/)[0].toLowerCase();
    if (name === "script-src") return `${d} ${ORIGIN}`;
    if (name === "frame-src") { framed = true; return `${d} ${ORIGIN}`; }
    return d;
  });
  if (!framed) out.push(`frame-src ${ORIGIN}`);
  return out.join("; ");
}

/* What a refusal says. Plain, and never a word about why a script failed. */
export const REFUSED = {
  missing: { status: 403, message: "We could not tell that a person pressed the button. Wait for the check above the button to finish, then press it again. The check needs JavaScript switched on in this browser." },
  failed: { status: 403, message: "The check that a person pressed the button did not pass. Press the button again; if it fails again, try another browser or network." },
  expired: { status: 403, message: "The check above the button ran out. Press the button again." },
  unreachable: { status: 503, message: "We could not run the check that a person pressed the button just now, so no email was sent. Try again in a minute." },
};
/* Siteverify's codes for a fault on OUR side or Cloudflare's, not the
 * visitor's: a wrong or missing secret, a malformed request, an internal
 * error. The visitor can do nothing about them, so they read as "not just
 * now" (503), and the owner sees 503s rather than a crowd told they failed. */
const OURS = new Set(["missing-input-secret", "invalid-input-secret", "bad-request", "internal-error"]);

const deadline = () =>
  (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
    ? AbortSignal.timeout(WAIT_MS) : undefined);

/* null when the sign-in email may go on (the check is off, or it passed);
 * otherwise one of REFUSED, to answer with. `form` is the request's parsed
 * form data. Siteverify is asked only for a token that could be one. */
export async function checkHuman(request, env, form) {
  if (!siteKey(env)) return null;
  const token = form && typeof form.get === "function" ? form.get(FIELD) : null;
  if (typeof token !== "string" || !token || token.length > MAX_TOKEN) return REFUSED.missing;
  let result = null;
  try {
    const body = new URLSearchParams({ secret: value(env.TURNSTILE_SECRET), response: token });
    const ip = request.headers.get("cf-connecting-ip");
    if (ip) body.set("remoteip", ip);
    const res = await fetch(SITEVERIFY, { method: "POST", body, signal: deadline(),
      headers: { "content-type": "application/x-www-form-urlencoded" } });
    if (!res.ok) return REFUSED.unreachable;
    result = await res.json();
  } catch {
    return REFUSED.unreachable;
  }
  if (!result || typeof result !== "object") return REFUSED.unreachable;
  const codes = Array.isArray(result["error-codes"]) ? result["error-codes"] : [];
  if (result.success !== true) {
    if (codes.some((c) => OURS.has(c))) return REFUSED.unreachable;
    return codes.includes("timeout-or-duplicate") ? REFUSED.expired : REFUSED.failed;
  }
  // A PASSED TOKEN FOR SOMETHING ELSE IS NOT A PASS: made by a widget for
  // another action, or on a host other than the one the form posted to
  if (result.action !== ACTION || result.hostname !== new URL(request.url).hostname) return REFUSED.failed;
  return null;
}
