/* The morning alert digests' alarm clock: what time it is in New York, and
 * how to ask GitHub to run the digest workflow.
 *
 * WHY A WORKER AND NOT GITHUB'S OWN SCHEDULE (owner, 2026-12-11: the alerts
 * promise "every weekday morning" and arrived in the afternoon or evening;
 * "Send them in the morning"). refresh.yml is scheduled at 05:23 UTC and its
 * runs of 12-05 to 12-10 started between 14:32 and 21:03 UTC: GitHub starts a
 * scheduled run when it has room, hours late. A Cron Trigger starts on the
 * minute, so the Worker keeps the time and GitHub only does the work: at
 * 06:30 Eastern on a weekday it asks GitHub to run digest.yml now
 * (workflow_dispatch), which sends from the board last night's crawl
 * committed. digest.yml keeps a late schedule of its own as the fallback.
 *
 * EASTERN TIME BY ITS RULE, NOT BY A TIME-ZONE DATABASE. Cron Triggers run in
 * UTC, so wrangler.toml schedules both 10:30 UTC (06:30 EDT) and 11:30 UTC
 * (06:30 EST) and isSendTime keeps the one that is the 6 o'clock hour in New
 * York. The offset is computed from the US rule in force since 2007 (daylight
 * time from 2:00 on the second Sunday of March to 2:00 on the first Sunday of
 * November) rather than through Intl's time-zone data, so it needs nothing
 * from the runtime and cannot throw. selftest compares it with Python's
 * America/New_York for every half hour of 2026-2032
 * (check_the_morning_clock_keeps_eastern_time): if the law changes, that
 * check fails as soon as the time-zone data does.
 *
 * A SECOND RUN IS HARMLESS, A MISSING ONE IS NOT. dispatch() retries a
 * GitHub answer of 5xx or 429 or a dropped connection, and the request that
 * failed may have started a run anyway; send_digests.py claims the day with
 * a git tag before it mails, so a second run sends nothing.
 */

export const REPO = "westjw/govtech-dock";
export const WORKFLOW = "digest.yml";
export const SEND_HOUR_ET = 6;

// the day of the month of the nth Sunday of a month (month 0-11), in UTC
function nthSunday(year, month, n) {
  const first = new Date(Date.UTC(year, month, 1)).getUTCDay();   // 0 = Sunday
  return 1 + ((7 - first) % 7) + 7 * (n - 1);
}

/* {date: "YYYY-MM-DD", hour, minute, weekday (0 = Sunday), dst} in New York
 * for an instant in milliseconds. Daylight time begins at 07:00 UTC (2:00
 * EST) on the second Sunday of March and ends at 06:00 UTC (2:00 EDT) on the
 * first Sunday of November. */
export function eastern(ms) {
  const y = new Date(ms).getUTCFullYear();
  const begins = Date.UTC(y, 2, nthSunday(y, 2, 2), 7);
  const ends = Date.UTC(y, 10, nthSunday(y, 10, 1), 6);
  const dst = ms >= begins && ms < ends;
  const local = new Date(ms - (dst ? 4 : 5) * 3600 * 1000);
  return { date: local.toISOString().slice(0, 10), hour: local.getUTCHours(),
           minute: local.getUTCMinutes(), weekday: local.getUTCDay(), dst };
}

/* Whether a Cron Trigger firing at `ms` is the weekday morning send: the
 * 6 o'clock hour in New York, Monday to Friday. The weekday is New York's
 * too, so a cron line that forgot MON-FRI still sends nothing at a weekend. */
export function isSendTime(ms) {
  const et = eastern(ms);
  return et.hour === SEND_HOUR_ET && et.weekday >= 1 && et.weekday <= 5;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* Ask GitHub to run digest.yml on main. Resolves {sent: true, status,
 * attempts}, or {sent: false} when the token is not set: the Worker is OFF
 * until the owner adds GITHUB_DISPATCH_TOKEN, and then does nothing at all.
 * Throws when GitHub refused or never answered, so the Cron event is marked
 * failed in the dashboard; digest.yml's fallback schedule still runs. The
 * log never carries the token or GitHub's answer body. */
export async function dispatch(env, { fetchImpl = fetch, wait = sleep } = {}) {
  const token = env && env.GITHUB_DISPATCH_TOKEN;
  if (!token) {
    console.log("GITHUB_DISPATCH_TOKEN is not set: the morning trigger is off, nothing asked");
    return { sent: false, why: "not configured" };
  }
  const url = `https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`;
  let last = "no attempt";
  for (let attempt = 1; attempt <= 3; attempt++) {
    if (attempt > 1) await wait(5000 * (attempt - 1));
    let res;
    try {
      res = await fetchImpl(url, {
        method: "POST",
        headers: {
          authorization: `Bearer ${token}`,
          accept: "application/vnd.github+json",
          "content-type": "application/json",
          "user-agent": "sledjobs-digest-clock",
          "x-github-api-version": "2022-11-28",
        },
        body: JSON.stringify({ ref: "main" }),
      });
    } catch (e) {
      last = `no answer (${(e && e.name) || "error"})`;
      continue;
    }
    if (res.ok) {
      console.log(`asked GitHub to run ${WORKFLOW} (HTTP ${res.status}, attempt ${attempt})`);
      return { sent: true, status: res.status, attempts: attempt };
    }
    last = `HTTP ${res.status}`;
    // a refusal (a bad or expired token, a workflow GitHub cannot find) says
    // the same thing on every attempt
    if (res.status < 500 && res.status !== 429) break;
  }
  throw new Error(`could not ask GitHub to run ${WORKFLOW}: ${last}`);
}
