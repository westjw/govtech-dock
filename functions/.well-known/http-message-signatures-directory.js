/* THE CRAWLER'S KEY DIRECTORY (Web Bot Auth, owner 2026-12-19: "set up the
 * Cloudflare verified bot for Gusto"):
 * GET /.well-known/http-message-signatures-directory.
 *
 * The public half of the key our crawler signs its HTTP requests with
 * (scripts/bot_auth.py; signing PAUSED since 2026-12-23 until Cloudflare
 * verifies the key - bot_auth.CLOUDFLARE_VERIFIED - but this stays served,
 * as Cloudflare must read it to verify us), as a JWK set, so Cloudflare - and any site - can
 * check that a request signed with keyid=<thumbprint> is ours. Cloudflare
 * reads it when the bot is registered and asks that the answer be signed
 * itself, once per key, for @authority sledjobs.com: that signature is
 * static public material, made on the owner's Mac by
 * `python3 scripts/bot_auth.py --sign-directory` and kept in
 * functions/_bot_directory.js for a year. No sign-in, no cookie: OPEN in
 * functions/_gate.js, and the root middleware leaves a non-HTML answer's
 * headers alone. Never a private member ("d"): the record holds crv, kty
 * and x only, and selftest checks it.
 */
import { onSite } from "../_session.js";
import { DIRECTORY } from "../_bot_directory.js";

export const CONTENT_TYPE = "application/http-message-signatures-directory+json";

export function body() {
  const { crv, kty, x } = DIRECTORY.jwk;
  return JSON.stringify({ keys: [{ crv, kty, x }] });
}

export function headers() {
  return {
    "content-type": CONTENT_TYPE,
    "cache-control": "public, max-age=86400",
    "signature-input": DIRECTORY.signature_input,
    "signature": DIRECTORY.signature,
  };
}

export async function onRequestGet({ request }) {
  const away = onSite(new URL(request.url));
  if (away) return new Response(null, { status: 302, headers: { location: away, "cache-control": "no-store" } });
  return new Response(request.method === "HEAD" ? null : body(), { status: 200, headers: headers() });
}

export const onRequestHead = onRequestGet;
