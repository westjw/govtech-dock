/* Drive deploy/digest-cron (the morning digests' alarm clock) for real: the
 * actual modules imported, GitHub replaced by a fake that counts what it is
 * asked, and no network.
 *
 * Prints one JSON object. selftest (check_the_morning_clock_keeps_eastern_time)
 * compares the clock with Python's America/New_York and judges the rest;
 * nothing is judged here, so the verdicts are written in Python and not read
 * back from the code under test.
 */
const clock = await import("../deploy/digest-cron/clock.js");
const worker = (await import("../deploy/digest-cron/worker.js")).default;

const out = { repo: clock.REPO, workflow: clock.WORKFLOW };

// ---- New York's clock, every half hour of 2026-2032 --------------------------
// one "YYYYMMDDHHMMw" (w: weekday, 0 Sunday) and one isSendTime bit an instant
const START = Date.UTC(2026, 0, 1), END = Date.UTC(2033, 0, 1), STEP = 30 * 60 * 1000;
const et = [], fire = [];
for (let ms = START; ms < END; ms += STEP) {
  const e = clock.eastern(ms);
  et.push(e.date.replaceAll("-", "") + String(e.hour).padStart(2, "0") +
          String(e.minute).padStart(2, "0") + e.weekday);
  fire.push(clock.isSendTime(ms) ? "1" : "0");
}
out.start = START; out.step = STEP;
out.eastern = et.join(";");
out.fires = fire.join("");

// ---- what GitHub is asked ------------------------------------------------------
const said = [];
const realLog = console.log;
console.log = (...a) => said.push(a.join(" "));

function fakeGitHub(answers) {
  const calls = [];
  const f = async (url, init) => {
    calls.push({ url: String(url), method: init && init.method,
                 headers: Object.fromEntries(Object.entries((init && init.headers) || {})
                                             .map(([k, v]) => [k.toLowerCase(), v])),
                 body: init && init.body });
    const a = answers[Math.min(calls.length - 1, answers.length - 1)];
    if (a === "throw") throw new TypeError("network down");
    return new Response(null, { status: a });
  };
  return { f, calls };
}
const noWait = async () => {};
const TOKEN = "selftest-not-a-token";

async function run(name, env, answers) {
  const g = fakeGitHub(answers);
  let result = null, threw = null;
  try {
    result = await clock.dispatch(env, { fetchImpl: g.f, wait: noWait });
  } catch (e) {
    threw = String(e && e.message);
  }
  out[name] = { calls: g.calls, result, threw };
}
await run("no_token", {}, [204]);
await run("empty_token", { GITHUB_DISPATCH_TOKEN: "" }, [204]);
await run("ok", { GITHUB_DISPATCH_TOKEN: TOKEN }, [204]);
await run("busy_then_ok", { GITHUB_DISPATCH_TOKEN: TOKEN }, [503, 502, 204]);
await run("rate_then_ok", { GITHUB_DISPATCH_TOKEN: TOKEN }, [429, 204]);
await run("refused", { GITHUB_DISPATCH_TOKEN: TOKEN }, [401]);
await run("not_found", { GITHUB_DISPATCH_TOKEN: TOKEN }, [404]);
await run("down", { GITHUB_DISPATCH_TOKEN: TOKEN }, [503]);
await run("no_answer", { GITHUB_DISPATCH_TOKEN: TOKEN }, ["throw"]);

// ---- the Worker's scheduled handler, through global fetch ----------------------
// (dispatch's default fetchImpl is the global one, as in the runtime)
const slots = {
  winter_monday_1030: Date.UTC(2026, 0, 12, 10, 30),   // 05:30 EST
  winter_monday_1130: Date.UTC(2026, 0, 12, 11, 30),   // 06:30 EST: asks
  summer_monday_1030: Date.UTC(2026, 6, 13, 10, 30),   // 06:30 EDT: asks
  summer_monday_1130: Date.UTC(2026, 6, 13, 11, 30),   // 07:30 EDT
  winter_saturday_1130: Date.UTC(2026, 0, 10, 11, 30), // 06:30 EST on a Saturday
};
out.scheduled = {};
const realFetch = globalThis.fetch;
for (const [name, when] of Object.entries(slots)) {
  for (const env of [{ GITHUB_DISPATCH_TOKEN: TOKEN }, {}]) {
    const g = fakeGitHub([204]);
    globalThis.fetch = g.f;
    let threw = null;
    try {
      await worker.scheduled({ scheduledTime: when, cron: "" }, env, { waitUntil() {} });
    } catch (e) {
      threw = String(e && e.message);
    }
    out.scheduled[name + (env.GITHUB_DISPATCH_TOKEN ? "" : "_no_token")] = { calls: g.calls.length, threw };
  }
}
globalThis.fetch = realFetch;
console.log = realLog;
out.logged = said;
console.log(JSON.stringify(out));
