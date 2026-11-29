/* Drive functions/api/saved.js for CORS: the real module, a D1 stand-in that
 * answers every statement with nothing (this file asks about HEADERS, not
 * rows; the rows are saved_harness.mjs's), sign-ins minted by
 * functions/_session.js. Prints one JSON object; selftest asserts on it
 * (check_saved_roles_reach_only_the_hunter_origin).
 *
 * The Job Hunter page at https://hunter.sledjobs.com may read GET /api/saved
 * with the person's sign-in cookie (owner, 2026-11-28); nothing else may.
 */
const session = await import("../functions/_session.js");
const mod = await import("../functions/api/saved.js");
const SECRET = "y".repeat(48);

const okDb = {
  prepare: (sql) => { const s = { _sql: sql, bind: () => s, all: async () => ({ results: [] }),
    first: async () => null, run: async () => ({ success: true, meta: { changes: 0 } }) }; return s; },
  batch: async (stmts) => stmts.map(() => ({ success: true, results: [] })),
};
// a database that is down: the module keeps "the tables exist" once it has
// seen them, so the failure that reaches a GET is the read itself
const down = async () => { throw new Error("D1 is down"); };
const brokenDb = { prepare: () => ({ bind: () => ({ all: down }), all: down }), batch: down };

const cookie = (await session.sessionCookie({ SESSION_SECRET: SECRET },
  ["cors", "harness"].join(".") + "@example.org", "email")).split(";")[0];

function request(method, origin, withCookie) {
  const headers = { "content-type": "application/json" };
  if (withCookie) headers.cookie = cookie;
  if (origin !== null) headers.origin = origin;
  return new Request("https://sledjobs.com/api/saved", {
    method, headers, body: method === "GET" ? undefined : JSON.stringify({ saved: [], removed: {} }) });
}
async function ask(method, origin, { env, withCookie = true } = {}) {
  const fn = method === "GET" ? mod.onRequestGet : mod.onRequestPost;
  const res = await fn({ request: request(method, origin, withCookie), env: env || { SESSION_SECRET: SECRET, DB: okDb } });
  return { status: res.status,
    acao: res.headers.get("access-control-allow-origin"),
    acac: res.headers.get("access-control-allow-credentials"),
    vary: res.headers.get("vary") };
}

const HUNTER = "https://hunter.sledjobs.com";
const out = {};
// the one origin, on every answer a GET can give
out.list = await ask("GET", HUNTER);
out.not_signed_in = await ask("GET", HUNTER, { withCookie: false });
out.not_configured = await ask("GET", HUNTER, { env: { SESSION_SECRET: SECRET } });
out.unavailable = await ask("GET", HUNTER, { env: { SESSION_SECRET: SECRET, DB: brokenDb } });
// every other origin: no permission, and Vary on the answer all the same
const strangers = ["https://sledjobs.com", "https://www.sledjobs.com", "http://hunter.sledjobs.com",
  "https://hunter.sledjobs.com.evil.test", "https://evilhunter.sledjobs.com", "https://hunter.sledjobs.com:8443",
  "https://HUNTER.sledjobs.com", "https://hunter.solesourcejobs.com", "https://x.hunter.sledjobs.com",
  "https://evil.example", "null", "*", ""];
out.strangers = {};
for (const o of strangers) out.strangers[o || "(empty)"] = await ask("GET", o);
out.no_origin = await ask("GET", null);
// a POST never gets it, even from the hunter origin (and stays refused from there)
out.post_hunter = await ask("POST", HUNTER);
out.post_own = await ask("POST", "https://sledjobs.com");
console.log(JSON.stringify(out));
