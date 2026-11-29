/* DRIVE THE CORS ANSWER OF GET /api/saved THE WAY THE EDGE DOES, and say what
 * every layer did. Prints one JSON object; selftest asserts on it
 * (check_saved_roles_reach_only_the_hunter_origin).
 *
 * The Job Hunter page at https://hunter.sledjobs.com may read GET /api/saved
 * with the person's sign-in cookie (owner, 2026-11-28); nothing else may.
 *
 * THREE WAYS IN, because the first version drove only the first and passed
 * while the answer the page most needs was missing:
 *   direct  functions/api/saved.js called on its own (onRequestGet/Post): the
 *           route is right by itself.
 *   chain   the REAL root middleware (functions/_middleware.js: the gate, the
 *           frame and policy headers, the cache rules, the owner's tag, and the
 *           outermost CORS layer) with next() dispatching to the route the way
 *           Pages does - the export named for the method, and a 404 from the
 *           asset server where there is none. This is what the browser sees:
 *           a signed-out, expired or bad cookie is refused by the GATE, and
 *           the route never runs.
 *   unit    functions/_cors.js on responses made up to be awkward.
 *
 * Everything is recorded, not judged: the verdicts are the check's, in Python,
 * written from the contract and not from this file. No network: fetch is
 * replaced by one that fails (which is how Access's keys come to be
 * unreadable), D1 is a stand-in that answers nothing, sign-ins are minted by
 * functions/_session.js itself. Addresses are built from parts, and live at a
 * reserved domain.
 */
const session = await import("../functions/_session.js");
const mod = await import("../functions/api/saved.js");
// a module that is missing or will not load is the check's finding to report
let corsMod = null;
try { corsMod = await import("../functions/_cors.js"); } catch { corsMod = null; }
const mw = await import("../functions/_middleware.js");
const { GATED } = await import("../functions/_gate.js");
const SECRET = "y".repeat(48);

// no sockets: the keys Access signs with cannot be fetched
globalThis.fetch = async () => { throw new Error("no network in this harness"); };

const okDb = {
  prepare: (sql) => { const s = { _sql: sql, bind: () => s, all: async () => ({ results: [] }),
    first: async () => null, run: async () => ({ success: true, meta: { changes: 0 } }) }; return s; },
  batch: async (stmts) => stmts.map(() => ({ success: true, results: [] })),
};
// a database that is down: the module keeps "the tables exist" once it has
// seen them, so the failure that reaches a GET is the read itself (the first
// answer below must therefore be a good one)
const down = async () => { throw new Error("D1 is down"); };
const brokenDb = { prepare: () => ({ bind: () => ({ all: down }), all: down }), batch: down };
const assets404 = { fetch: async () => new Response("not found", { status: 404 }) };

const ENV = { SESSION_SECRET: SECRET, DB: okDb, ASSETS: assets404 };
const PLAIN = { SESSION_SECRET: SECRET, ASSETS: assets404 };           // no database bound
const DOWN = { SESSION_SECRET: SECRET, DB: brokenDb, ASSETS: assets404 };
// an environment whose database binding throws when it is touched: the route
// itself throws, which no handler of its own catches
const THROWS = { SESSION_SECRET: SECRET, ASSETS: assets404, get DB() { throw new Error("the binding fell over"); } };

// ---- sign-ins, minted by the site's own code ---------------------------------
const email = ["cors", "harness"].join(".") + "@example.org";
const cookieOf = (setCookie) => setCookie.split(";")[0];
const good = cookieOf(await session.sessionCookie({ SESSION_SECRET: SECRET }, email, "email"));
const t0 = session.now();
const expired = `${session.SESSION}=` + await session.seal({ SESSION_SECRET: SECRET }, "session",
  { v: 1, e: email, m: "email", iat: t0 - 4000, exp: t0 - 10 });
const foreign = cookieOf(await session.sessionCookie({ SESSION_SECRET: "z".repeat(48) }, email, "email"));
const garbage = `${session.SESSION}=not.a.session`;
// something shaped like an Access token, whose signing keys cannot be read
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
const accessToken = `${b64({ alg: "RS256", kid: "k1", typ: "JWT" })}.${b64({ email })}.${"s".repeat(43)}`;

// ---- the route, as Pages dispatches it ---------------------------------------
const notFound = () => new Response("not found", { status: 404, headers: { "content-type": "text/plain" } });
const standIn = () => new Response(JSON.stringify({ stand_in: true }),
  { status: 200, headers: { "content-type": "application/json" } });
/* Pages calls the export named for the method (onRequestGet, onRequestPost,
 * onRequestOptions...) or a bare onRequest, and nothing else; a request no
 * export takes goes on to the asset server (a 404 here). `everywhere` sends
 * every path to this route, the worst case a spelling Pages might map to it. */
function dispatch(context, everywhere) {
  const path = new URL(context.request.url).pathname;
  if (path === "/api/saved" || everywhere) {
    const m = context.request.method;
    const fn = mod["onRequest" + m[0] + m.slice(1).toLowerCase()] || mod.onRequest;
    return fn ? fn(context) : notFound();
  }
  return standIn();                       // some other route: it answers 200
}

// layers that add a header AFTER the route has answered, inside the chain
const AFTER = {
  star: (res) => { res.headers.set("Access-Control-Allow-Origin", "*"); },
  reflect: (res, request) => {
    const o = request.headers.get("Origin");
    if (o) { res.headers.set("Access-Control-Allow-Origin", o); res.headers.set("Access-Control-Allow-Credentials", "true"); }
  },
  extras: (res) => {
    res.headers.set("Access-Control-Allow-Headers", "*");
    res.headers.set("Access-Control-Allow-Methods", "GET, POST, DELETE");
    res.headers.set("Access-Control-Max-Age", "86400");
    res.headers.set("Access-Control-Expose-Headers", "*");
  },
  vary_cookie: (res) => { res.headers.set("Vary", "Cookie"); },
};

const answers = [];
/* One request, through `via`, recorded. */
async function ask(label, via, { method = "GET", path = "/api/saved", origin = null, cookie = null, headers = {},
  env = ENV, after = null, nextThrows = false, everywhere = false, body } = {}) {
  const h = new Headers(headers);
  if (origin !== null) h.set("origin", origin);
  if (cookie) h.set("cookie", cookie);
  const send = body !== undefined ? body : (method === "GET" || method === "HEAD" || method === "OPTIONS") ? undefined
    : JSON.stringify({ saved: [], removed: {} });
  if (send !== undefined) h.set("content-type", "application/json");
  const request = new Request(`https://sledjobs.com${path}`, { method, headers: h, body: send });
  const rec = { label, via, method, path, pathname: new URL(request.url).pathname, origin,
    reached: false, threw: false };
  let res;
  try {
    if (via === "direct") {
      const fn = method === "GET" ? mod.onRequestGet : mod.onRequestPost;
      res = await fn({ request, env });
      rec.reached = true;
    } else {
      res = await mw.onRequest({ request, env, next: async () => {
        rec.reached = true;
        if (nextThrows) throw new Error("something in the chain fell over");
        const r = await dispatch({ request, env }, everywhere);
        if (after) AFTER[after](r, request);
        return r;
      } });
    }
  } catch (e) {
    rec.threw = true;
    answers.push(rec);
    return rec;
  }
  let text = "";
  try { text = await res.text(); } catch { text = ""; }
  let error = null;
  if (/json/.test(res.headers.get("content-type") || "")) { try { error = JSON.parse(text).error ?? null; } catch { error = null; } }
  Object.assign(rec, {
    status: res.status, error,
    acao: res.headers.get("access-control-allow-origin"),
    acac: res.headers.get("access-control-allow-credentials"),
    acx: [...res.headers.keys()].filter((k) => k.startsWith("access-control-")).sort(),
    vary: res.headers.get("vary"),
    cache: res.headers.get("cache-control"),
  });
  answers.push(rec);
  return rec;
}

const HUNTER = "https://hunter.sledjobs.com";
// the origins that must get nothing: look-alikes of every kind, and the odd
const STRANGERS = ["https://sledjobs.com", "https://www.sledjobs.com", "http://hunter.sledjobs.com",
  "https://hunter.sledjobs.com.evil.test", "https://evilhunter.sledjobs.com", "https://hunter.sledjobs.com:8443",
  "https://hunter.sledjobs.com:443", "https://HUNTER.sledjobs.com", "https://hunter.sledjobs.com/",
  "https://hunter.solesourcejobs.com", "https://x.hunter.sledjobs.com", "https://hunter.sledjobs.com.",
  "https://evil.example", "null", "*", "", `${HUNTER}, https://evil.example`];
const ORIGINS = [HUNTER, ...STRANGERS, null];

// ---- 1. THE ROUTE ON ITS OWN -------------------------------------------------
for (const o of ORIGINS) {
  await ask("signed_in", "direct", { origin: o, cookie: good });       // the first answer is a good one: see brokenDb
  await ask("signed_out", "direct", { origin: o });
  await ask("not_configured", "direct", { origin: o, cookie: good, env: PLAIN });
  await ask("db_down", "direct", { origin: o, cookie: good, env: DOWN });
}
await ask("post_hunter", "direct", { method: "POST", origin: HUNTER, cookie: good });
await ask("post_own", "direct", { method: "POST", origin: "https://sledjobs.com", cookie: good });
// a spelling of the path other than the one: the route says nothing for it either
await ask("other_path", "direct", { path: "/api/saved/", origin: HUNTER, cookie: good });

// ---- 2. THE WHOLE CHAIN, as the browser meets it -------------------------------
const STATES = {
  signed_in: { cookie: good },
  session_with_access_down: { cookie: good, headers: { "Cf-Access-Jwt-Assertion": accessToken } },
  signed_out: {},
  expired: { cookie: expired },
  bad_cookie: { cookie: garbage },
  foreign_secret: { cookie: foreign },
  access_down: { headers: { "Cf-Access-Jwt-Assertion": accessToken } },
  not_configured: { cookie: good, env: PLAIN },
  db_down: { cookie: good, env: DOWN },
  route_throws: { cookie: good, env: THROWS },
  next_throws: { cookie: good, nextThrows: true },
};
for (const [state, opts] of Object.entries(STATES)) {
  for (const o of ORIGINS) await ask(state, "chain", { ...opts, origin: o });
}
// the same request with a query string is the same path: the page may add one
await ask("query_string", "chain", { path: "/api/saved?t=1", origin: HUNTER, cookie: good });
await ask("query_string_signed_out", "chain", { path: "/api/saved?t=1", origin: HUNTER });

// a layer that adds a header after the route has answered cannot get past it
for (const after of Object.keys(AFTER)) {
  for (const o of [HUNTER, "https://evil.example", "https://www.sledjobs.com", null]) {
    await ask(`after_${after}`, "chain", { origin: o, cookie: good, after });
  }
}

// every other METHOD: nothing, from the hunter origin, signed in and not
for (const method of ["POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]) {
  await ask(`method_${method}`, "chain", { method, origin: HUNTER, cookie: good });
  await ask(`method_${method}_signed_out`, "chain", { method, origin: HUNTER });
}
// a preflight, the way a browser asks it (no cookie), and with one for good measure
const PREFLIGHT = { "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "x-requested-with" };
await ask("preflight", "chain", { method: "OPTIONS", origin: HUNTER, headers: PREFLIGHT });
await ask("preflight_signed_in", "chain", { method: "OPTIONS", origin: HUNTER, headers: PREFLIGHT, cookie: good });
await ask("post_hunter", "chain", { method: "POST", origin: HUNTER, cookie: good });
await ask("post_own", "chain", { method: "POST", origin: "https://sledjobs.com", cookie: good });

// every other PATH: nothing at all, even for the hunter origin
const OTHERS = ["/api/me", "/api/alerts", "/api/whoami", "/api/savedx", "/api/saved/x", "/x/api/saved",
  "/api/saved%2F", "//api/saved", "/", "/data/board.json"];
for (const p of OTHERS) {
  await ask("other_path", "chain", { path: p, origin: HUNTER, cookie: good });
  await ask("other_path_signed_out", "chain", { path: p, origin: HUNTER });
  await ask("other_path_no_origin", "chain", { path: p, cookie: good });
}
// ... and where Pages might send such a spelling to this very route: still nothing
for (const p of ["/api/saved/", "/API/saved", "/api/savedx", "/api/saved/x", "/api/Saved"]) {
  await ask("routed_elsewhere", "chain", { path: p, origin: HUNTER, cookie: good, everywhere: true });
  await ask("routed_elsewhere_signed_out", "chain", { path: p, origin: HUNTER, everywhere: true });
}
// a throw on any other path, or on this path by another method, is still the
// platform's own: it is not made into an answer
for (const p of ["/api/me", "/api/savedx", "/api/saved/"]) {
  await ask("other_path_throws", "chain", { path: p, origin: HUNTER, cookie: good, nextThrows: true });
}
for (const method of ["POST", "OPTIONS", "HEAD", "PUT"]) {
  await ask("other_method_throws", "chain", { method, origin: HUNTER, cookie: good, nextThrows: true });
}

// ---- 3. functions/_cors.js on responses made up to be awkward ---------------
async function unitTests(corsMod) {
  const unit = {};
  const reqFor = (origin, { method = "GET", path = "/api/saved" } = {}) =>
    new Request(`https://sledjobs.com${path}`, { method, headers: origin === null ? {} : { origin } });
  async function shape(res) {
    return { status: res.status, text: await res.text(), acx: [...res.headers.keys()].filter((k) => k.startsWith("access-control-")).sort(),
      acao: res.headers.get("access-control-allow-origin"), acac: res.headers.get("access-control-allow-credentials"),
      vary: res.headers.get("vary"), keep: res.headers.get("x-keep"), type: res.headers.get("content-type") };
  }
  const awkward = () => new Response("kept body", { status: 403, headers: { "content-type": "application/json",
    "x-keep": "1", "vary": "Cookie", "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*",
    "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Max-Age": "600", "Access-Control-Expose-Headers": "x-keep",
    "Access-Control-Allow-Credentials": "false" } });
  unit.awkward = {};
  for (const [name, o] of [["hunter", HUNTER], ["stranger", "https://evil.example"], ["none", null]]) {
    unit.awkward[name] = await shape(corsMod.withCors(awkward(), reqFor(o)));
  }
  // the answer that is already merged once is not merged twice
  unit.twice = await shape(corsMod.withCors(corsMod.withCors(awkward(), reqFor(HUNTER)), reqFor(HUNTER)));
  // a response whose headers cannot be changed (a redirect, a fetched answer) is still answered
  try {
    const wrapped = corsMod.withCors(Response.redirect("https://sledjobs.com/elsewhere", 302), reqFor(HUNTER));
    unit.frozen = { status: wrapped.status, location: wrapped.headers.get("location"), acao: wrapped.headers.get("access-control-allow-origin") };
  } catch (e) { unit.frozen = { threw: String(e && e.message) }; }
  // a status that has no body (204, 205, 304), which a runtime may still report with an empty
  // stream for a body, is answered and not refused by the Response constructor (withOwner, in
  // functions/_middleware.js, guards the same case); node cannot make such a Response, so the
  // answer is made up
  unit.no_body = {};
  for (const status of [204, 205, 304]) {
    const made = { status, statusText: "", headers: new Headers(), body: new ReadableStream({ start(c) { c.close(); } }) };
    try {
      const r = corsMod.withCors(made, reqFor(HUNTER));
      unit.no_body[status] = { status: r.status, acao: r.headers.get("access-control-allow-origin") };
    } catch (e) { unit.no_body[status] = { threw: String(e && e.message) }; }
  }
  // for any other request the answer comes back as it is: nothing added, nothing taken off
  unit.other_request_untouched = {};
  for (const [name, r] of [["post", reqFor(HUNTER, { method: "POST" })], ["other_path", reqFor(HUNTER, { path: "/api/me" })],
                           ["trailing_slash", reqFor(HUNTER, { path: "/api/saved/" })]]) {
    const kept = corsMod.withCors(new Response("x", { status: 202, headers: { "access-control-allow-origin": "*" } }), r);
    unit.other_request_untouched[name] = { status: kept.status, acao: kept.headers.get("access-control-allow-origin"),
      vary: kept.headers.get("vary"), acac: kept.headers.get("access-control-allow-credentials") };
  }
  unit.reads = {};
  for (const [m, p] of [["GET", "/api/saved"], ["GET", "/api/saved?x=1"], ["POST", "/api/saved"], ["HEAD", "/api/saved"],
    ["OPTIONS", "/api/saved"], ["GET", "/api/saved/"], ["GET", "/API/saved"], ["GET", "/api/savedx"], ["GET", "/api/saved/x"],
    ["GET", "/x/api/saved"], ["GET", "/"]]) {
    unit.reads[`${m} ${p}`] = corsMod.readsSaved(reqFor(null, { method: m, path: p }));
  }
  unit.hunter = {};
  for (const o of ORIGINS) unit.hunter[o === null ? "(none)" : o || "(empty)"] = corsMod.isHunter(reqFor(o));
  return unit;
}

// ---- what the modules export (the router reads these names) -------------------
const exportsOf = (m) => (m ? Object.keys(m).sort() : null);
console.log(JSON.stringify({
  gated: GATED, hunter_origin: corsMod && corsMod.HUNTER_ORIGIN, saved_path: corsMod && corsMod.SAVED_PATH,
  exports: { saved: exportsOf(mod), cors: exportsOf(corsMod), middleware: exportsOf(mw) },
  origins: ORIGINS.length, answers, unit: corsMod ? await unitTests(corsMod) : null }));
