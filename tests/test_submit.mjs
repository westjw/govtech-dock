/* Exercise the public submit endpoint the way Cloudflare will call it:
   real Request objects, a stubbed env, and a stubbed GitHub. */
const mod = await import(
  new URL("../functions/api/submit.js", import.meta.url).href
);

let failures = 0;
const check = (ok, label) => {
  console.log(`${ok ? "ok  " : "FAIL"} ${label}`);
  if (!ok) failures++;
};
/* A fresh store for the daily caps on every call (functions/_mail.js
   underDailyCap and the site's day), and a JSON body sent as JSON: since
   2026-10-28 the endpoint refuses anything else and refuses to run with no
   store to count in. selftest's check_a_submission_cannot_flood_the_public_repo
   runs this file and scripts/submit_harness.mjs, which tests the caps. */
const freshStore = () => {
  const m = new Map();
  return { async get(k) { return m.has(k) ? m.get(k) : null; },
           async put(k, v) { m.set(k, v); }, async delete(k) { m.delete(k); } };
};
const post = (body, env = {}) =>
  mod.onRequestPost({
    request: new Request("https://sledjobs.com/api/submit", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
    env: { ALERTS: freshStore(), ...env },
  });

// --- no token configured: says so, hands back the manual route
let r = await post({ website: "https://opengov.com" });
let j = await r.json();
check(r.status === 501 && j.error === "not_configured" && j.fallback.includes("add-company.yml"),
  "unconfigured endpoint reports it and offers the GitHub form");

// --- rejects things that are not company websites
for (const [bad, label] of [
  ["not a url", "free text"],
  ["javascript:alert(1)", "javascript: scheme"],
  ["http://localhost:8787/admin", "localhost"],
  ["https://u:p@evil.example.com", "embedded credentials"],
  ["", "empty"],
]) {
  const res = await post({ website: bad }, { GITHUB_SUBMIT_TOKEN: "x" });
  check(res.status === 400, `rejects ${label}`);
}

// --- honeypot: accepted silently, never reaches GitHub
let reached = false;
globalThis.fetch = async () => { reached = true; return new Response("{}", { status: 201 }); };
r = await post({ website: "https://opengov.com", company_fax: "spam" },
  { GITHUB_SUBMIT_TOKEN: "x" });
check(r.status === 200 && !reached, "honeypot submission never reaches GitHub");

// --- happy path: opens a labelled issue carrying ONLY the URL and the fixed
// line; what the visitor typed is kept privately in KV, never in the issue
// (legal check, 2026-11-22: the repo is public and the form says only the
// website is posted)
let sent = null;
globalThis.fetch = async (url, init) => {
  sent = { url, init, body: JSON.parse(init.body) };
  return new Response(JSON.stringify({ number: 42, html_url: "https://github.com/x/y/issues/42" }),
    { status: 201 });
};
const puts = [];
const keeping = () => {
  const m = new Map();
  return { async get(k) { return m.has(k) ? m.get(k) : null; },
           async put(k, v, o) { puts.push({ k, v, o }); m.set(k, v); },
           async delete(k) { m.delete(k); } };
};
const typed = "thanks @westjw, they sell to counties. Call me on 555-0100";
r = await post(
  { website: "https://www.opengov.com/products", context: typed },
  { GITHUB_SUBMIT_TOKEN: "secret-token", ALERTS: keeping() });
j = await r.json();
check(r.status === 200 && j.ok && j.number === 42, "happy path returns the issue");
check(sent.body.labels.includes("add-company"), "issue carries the add-company label");
check(sent.body.title === "Add: opengov.com", "title uses the bare hostname");
check(sent.body.body === "https://www.opengov.com/products\n\n" + mod.ISSUE_FOOTER +
      "\n" + mod.NOTE_LINE,
  "the public issue is the website and the fixed line, nothing else");
check(mod.NOTE_LINE === "A note came with this suggestion. It is not posted here.",
  "the issue says a note came, in fixed words, when one was written");
check(!/counties|555-0100|westjw/.test(sent.body.body),
  "nothing the visitor typed reaches the public issue");
const note = puts.find((p) => p.k === "submitnote:42");
check(note && JSON.parse(note.v).note.includes("555-0100") &&
      JSON.parse(note.v).website === "https://www.opengov.com/products",
  "what the visitor typed is kept privately, keyed by the issue it belongs to");
check(note && note.o && note.o.expirationTtl === 60 * 60 * 24 * mod.NOTE_DAYS && mod.NOTE_DAYS === 90,
  "the private note expires after the 90 days the form promises");
check(j.note_kept === true, "the caller is told the note was kept");
check(!JSON.parse(note.v).note.includes("@westjw"), "@mention is defused, cannot ping a person");
check(sent.init.headers.authorization === "Bearer secret-token", "token is sent to GitHub only");

// --- no note typed: nothing is kept
puts.length = 0;
r = await post({ website: "https://www.opengov.com/" },
  { GITHUB_SUBMIT_TOKEN: "secret-token", ALERTS: keeping() });
check(r.status === 200 && !puts.some((p) => p.k.startsWith("submitnote:")),
  "a submission with no note keeps nothing");
check(sent.body.body === "https://www.opengov.com/\n\n" + mod.ISSUE_FOOTER && j.note_kept !== false,
  "with no note, the issue says nothing about one");

// --- THE WEBSITE ONLY: a query, a fragment or a path that is not plain words
// never reaches the public issue or the private note (blind review,
// 2026-11-24: a link pasted from a marketing email carried the person who
// received it, and words typed after "#" were posted as part of the link)
for (const [label, website, want] of [
  ["a query", "https://www.acme-permits.example/?utm_source=newsletter&email=visitor%40example.com&mkt_tok=NzA0LVhZWi0x",
   "https://www.acme-permits.example/"],
  ["a fragment", "https://acme-permits.example/#Hi, I sell for them. Call me on 555-0100",
   "https://acme-permits.example/"],
  ["a query with an @mention", "https://acme-permits.example/products?ref=@octocat",
   "https://acme-permits.example/products"],
  ["a path with escapes", "https://acme-permits.example/Hi%20call%20me%20on%20555-0100",
   "https://acme-permits.example/"],
  ["a path with an @", "https://acme-permits.example/@octocat/profile", "https://acme-permits.example/"],
  ["a path past 100 characters", "https://acme-permits.example/" + "a".repeat(120),
   "https://acme-permits.example/"],
  ["the company's own section, kept", "https://www.acme-permits.example/public-safety/",
   "https://www.acme-permits.example/public-safety/"],
]) {
  puts.length = 0;
  r = await post({ website, context: "a note" },
    { GITHUB_SUBMIT_TOKEN: "secret-token", ALERTS: keeping() });
  const kept = puts.find((p) => p.k === "submitnote:42");
  check(r.status === 200 && sent.body.body.split("\n")[0] === want &&
        !/555-0100|example\.com|mkt_tok|octocat|aaaa{100}/.test(sent.body.body) &&
        kept && JSON.parse(kept.v).website === want,
    `only the website reaches the issue and the note: ${label}`);
}

// --- a note the store could not keep: the submission stands, and says so
r = await post({ website: "https://www.opengov.com/", context: "they sell to parks" },
  { GITHUB_SUBMIT_TOKEN: "secret-token",
    ALERTS: { ...keeping(),
              async put(k, v, o) { if (k.startsWith("submitnote:")) throw new Error("KV down"); } } });
j = await r.json();
check(r.status === 200 && j.ok && j.note_kept === false,
  "a note the store could not keep is reported as not kept");

// --- GitHub refusing: never leaks its response to the caller
globalThis.fetch = async () =>
  new Response(JSON.stringify({ message: "API rate limit exceeded for token abc123" }), { status: 403 });
r = await post({ website: "https://opengov.com" }, { GITHUB_SUBMIT_TOKEN: "secret-token" });
j = await r.json();
check(r.status === 502 && !JSON.stringify(j).includes("abc123") && !JSON.stringify(j).includes("rate limit"),
  "a GitHub failure never leaks its detail to an anonymous caller");

// --- GET is not a submission
r = await mod.onRequestGet();
check(r.status === 405, "GET is refused");

console.log(failures ? `\n${failures} FAILURES` : "\nall submit-endpoint checks passed");
process.exit(failures ? 1 : 0);
