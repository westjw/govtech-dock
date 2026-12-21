/* WHO MAY READ GET /api/saved FROM ANOTHER ORIGIN, said in one place (owner,
 * 2026-11-28, on Job Hunter: "it should take saved jobs and if you dont score
 * them on the popout on sledjobs, you should be able to see them and select to
 * score them on jobhunter").
 *
 * The Job Hunter page is at hunter.<DOMAIN>: the same SITE as this one, so the
 * browser sends the sign-in cookie (SameSite=Lax allows a same-site request),
 * and a different ORIGIN, so the browser hides the answer from the page unless
 * the answer says that page may read it. A page that cannot read an answer
 * sees a failed fetch, the same as the Mac being offline - not "403, not signed
 * in", which is the one thing it has to be able to read, to say "sign in on
 * SLED JOBS".
 *
 * WHAT IS SAID, and nothing more. For GET /api/saved - exactly that method and
 * exactly that path (a query string is the same path; /api/saved/, /api/savedx
 * and /api/saved/x are other paths and get nothing) - from the ONE origin
 * https://hunter.<DOMAIN>, compared whole (not www, not http, not a suffix,
 * prefix, port or other case of it, not "null", never "*"):
 *     Access-Control-Allow-Origin: that origin
 *     Access-Control-Allow-Credentials: true
 * and Vary: Origin on EVERY answer to that request, to other origins and to
 * none as well, so a cache cannot hand one origin's permission to another.
 * No Allow-Headers, Allow-Methods, Max-Age or Expose-Headers, and no OPTIONS
 * handler anywhere: a GET with no header of its own (Accept is fine) is a
 * "simple request" and is not preflighted. A POST, and every other path, gets
 * nothing at all.
 *
 * WHERE IT IS SAID: TWICE, and the second is the one that counts.
 *   functions/api/saved.js     its own answers, so the route is right when called
 *                              on its own;
 *   functions/_middleware.js   the answer of the WHOLE chain, outermost.
 * The gate (functions/_gate.js) runs before the route and answers a signed-out,
 * expired or unreadable sign-in ITSELF - 403 {error: "not_signed_in"}, or 503
 * when Access's keys cannot be read - and the route never runs. A permission
 * given only in saved.js therefore left out the very answer the page most needs
 * to read (the first version said it there alone, and its check drove only the
 * route, so it passed: review, 2026-11-28). The middleware also answers 503 when
 * something in the chain throws, which would otherwise be the platform's own
 * error page with no CORS at all.
 *
 * AND IT IS THE LAST WORD. withCors first removes every Access-Control-* header
 * the answer already carries, then says its own. A layer between the route and
 * the browser that adds a wildcard, a reflected origin, Allow-Headers or
 * Max-Age cannot get past it, now or after a later edit; and "the answer has
 * exactly these two headers" is a thing a test can assert.
 *
 * What this cannot reach: an answer that never meets our code (Cloudflare's own
 * refusals and challenges, an Access application whose path takes in this one,
 * the free plan's day of Functions requests spent with the project on "Fail
 * open") carries no CORS from anywhere. The page sees a failed fetch, says it
 * could not reach SLED JOBS and shows no list; it asks for a sign-in only when
 * it could read the 403 (checked against its web/app.js, 2026-12-05).
 */
import { DOMAIN } from "./_brand.js";

export const HUNTER_ORIGIN = `https://hunter.${DOMAIN}`;
export const SAVED_PATH = "/api/saved";

/* THE ONE REQUEST THIS IS FOR: a GET of exactly /api/saved. */
export function readsSaved(request) {
  return request.method === "GET" && new URL(request.url).pathname === SAVED_PATH;
}

/* THE ONE ORIGIN, compared whole. A request with no Origin header, or with
 * several (a browser sends one), is not it. */
export function isHunter(request) {
  return request.headers.get("Origin") === HUNTER_ORIGIN;
}

/* Origin among the tokens of Vary, once, with what the answer already varies
 * on kept (a later "Vary: Cookie" must survive, and must not drop Origin). */
function varyOnOrigin(headers) {
  const have = (headers.get("Vary") || "").split(",").map((t) => t.trim()).filter(Boolean);
  if (!have.some((t) => t.toLowerCase() === "origin")) have.push("Origin");
  headers.set("Vary", have.join(", "));
}

/* The answer, with this module's CORS decision on it. For anything but a GET
 * of /api/saved the answer is returned as it came. The copy is a new Response
 * so its headers can be changed whatever produced the original (a fetched or
 * redirect response has immutable ones). */
export function withCors(res, request) {
  if (!readsSaved(request)) return res;
  const nobody = res.status === 204 || res.status === 205 || res.status === 304;
  const out = new Response(nobody ? null : res.body, res);
  for (const name of [...out.headers.keys()]) {
    if (name.startsWith("access-control-")) out.headers.delete(name);
  }
  varyOnOrigin(out.headers);
  if (isHunter(request)) {
    out.headers.set("Access-Control-Allow-Origin", HUNTER_ORIGIN);
    out.headers.set("Access-Control-Allow-Credentials", "true");
  }
  return out;
}
