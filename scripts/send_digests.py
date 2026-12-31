#!/usr/bin/env python3
"""Send the day's alert digests. Runs in CI, after the refresh has committed.

Subscribers live in Cloudflare KV, never in this repository - the repository
is public. This reads them over the KV REST API, asks digest.py what each one
would receive today, and sends only where the answer is "something worth an
email".

Three rules that keep this from becoming a spam cannon:

  1. NOTHING IS SENT WITHOUT --send. A dry run is the default, prints what
     would go out, and touches nobody's inbox. The one irreversible thing this
     repository can do should not be the thing that happens when you run the
     file to see what it does.
  2. UNCONFIRMED ADDRESSES ARE SKIPPED, always, no flag to override.
  3. last_sent ADVANCES ONLY ON A SUCCESSFUL SEND. If the mail API is down,
     those roles ride along to the next digest instead of vanishing into a
     window nobody received.
  4. AND THE THIRD STATE, which rule 3 alone could not represent: the mail
     LEFT and last_sent could not be written. Rule 3 guards one direction -
     send fails, nothing is recorded, roles carry - and this is the inverse.
     It happened on 2026-09-10: a transient 401 from Cloudflare KV raised out
     of the loop and took the whole run down at the last step. Two harms, both
     invisible. Every subscriber after that one got nothing and was never
     told. And last_sent stayed stale, so the next digest clearing their
     volume floor repeats a window they already received. No duplicate
     actually went out, and only because the digest did not clear the floor on
     either following day - luck, not a guard.

     So: the KV write RETRIES, it never raises, one subscriber's failure never
     ends the loop, and a send we could not record is named on stderr AFTER
     everybody has been served. There is nowhere safe to write it down - CI
     is ephemeral, and no address or token may enter a tracked file - so
     saying it plainly is the honest limit. Who hears it, and whether the run
     fails, is kv_trouble's rule: the nightly NEVER fails over it (a warning,
     and one assigned issue from refresh.yml's alarm step), since a red
     daily-refresh skips the AE email and the digests (and skipped the role
     review until 2026-12-31); the morning on its
     turn and a person's --send fail; a dry run, which sent nothing, never
     does. The same for a subscription that could not be read, and for the
     list of subscriptions itself (KV.keys, asked three times).
  5. ONE DIGEST A DAY, AND ONE SENDER (owner, 2026-12-11: the alerts promise
     "every weekday morning" and arrived in the afternoon or evening, because
     GitHub starts the nightly hours late; "Send them in the morning").
     Two scheduled jobs can send: the nightly (refresh.yml, at the end of its
     run, as since 2026-09-01) and the morning (digest.yml, at 06:30 Eastern,
     woken by deploy/digest-cron). `--sender` names which one is asking, and
     the repository variable MORNING_DIGESTS decides whose turn it is: "1"
     and the morning sends, anything else (unset included) and the nightly
     does. Both ask the same question of the same value (whose_turn), so no
     value of it makes both senders or neither. A sender sends only after
     CLAIMING THE DAY: it creates the tag digests/<Eastern date> on GitHub,
     and git refuses to create a tag that exists, so of two runs that overlap
     (the morning trigger and its fallback schedule, a retried dispatch, a
     switch flipped between the evening and the next morning) one claims and
     the other sends nothing (claim_day). A claim nobody can settle, after
     three tries: the morning sends nothing and fails its run; a nightly
     standing in sends nothing; the nightly on its own turn (the morning not
     live) sends anyway, as it did before the claim existed. Neither nightly
     case fails daily-refresh, which the role review waits on.
  6. NOT ZERO EITHER. Once the morning sends, the nightly STANDS IN for a
     weekday the morning never claimed (its trigger broken and its fallback
     not run, or the switch flipped after a dry morning and before the
     nightly's send): from 09:00 New York time, once the morning window has
     passed, it claims the day itself
     and sends exactly what that morning would have sent, the roles through
     LAST night, so the next morning sends tonight's and nothing is mailed
     twice (role_of). Without it, a Wednesday on which neither ran cost a
     weekly subscriber a week. A stand-in that sent says so on the run: a
     warning, or a notice on the day the switch was turned on after that
     morning's dry run, when nothing is wrong (morning_ran_dry).

No address is ever printed in full: this runs in CI and CI logs are forever.

  python scripts/send_digests.py            # dry run, prints a plan
  python scripts/send_digests.py --send     # actually mails
  python scripts/send_digests.py --send --sender morning   # what digest.yml runs
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import brand   # noqa: E402
import digest  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
CF = "https://api.cloudflare.com/client/v4"
FROM = brand.FROM

# The repository variable that moves sending from the nightly to the morning,
# handed to both workflows' send steps as an environment variable.
SWITCH = "MORNING_DIGESTS"
SENDERS = ("nightly", "morning")
# refs/tags/digests/2026-12-15: the day's claim (claim_day)
CLAIM_PREFIX = "digests/"


def morning_is_live(value: "str | None") -> bool:
    """Whether MORNING_DIGESTS says the morning job sends. Exactly "1"
    (spaces around it forgiven); "true", "yes", "0" and unset all leave the
    nightly sending, as it did before the switch existed."""
    return (value or "").strip() == "1"


def whose_turn(sender: str, value: "str | None") -> bool:
    """Whether `sender` ("nightly" or "morning") is the one that sends.

    ONE FUNCTION FOR BOTH, ON PURPOSE. Two tests written separately (one in
    each workflow, say `== '1'` in one and `!= ''` in the other) can both pass
    for some value and both fail for another, which is two digests or none.
    Asked of one value by one function, exactly one sender is true for every
    value, and selftest drives it through the values a person might type."""
    if sender not in SENDERS:
        raise ValueError(f"unknown sender {sender!r}")
    return morning_is_live(value) == (sender == "morning")


# From this hour in New York the morning window has passed: a weekday no
# morning run has claimed by now is one the morning missed, and the nightly
# stands in for it (role_of). The window is the Worker's 06:30 run and the
# fallback schedule's (07:17 EST / 08:17 EDT when GitHub starts it on time).
# Before 09:00 an on-time nightly (GitHub does start it on time some nights,
# at 00:23) leaves the day to the morning.
#
# NOT NOON, WHICH IT WAS (review, 2026-12-14). The nightly reaches its send
# step at whatever hour GitHub started it plus about 2.5 hours; on a day the
# switch was flipped after a dry morning, a nightly sending at 10 or 11 did a
# dry run of its own and nobody sent that weekday. The morning has claimed the
# day by 09:00 on any morning it ran, so standing in from then on costs nothing
# but the stand-in's claim, which a late morning run then finds taken.
STAND_IN_FROM_HOUR = 9


def role_of(sender: str, value: "str | None", hour: int) -> str:
    """What a scheduled run does: "send" on its turn; "stand-in" for the
    nightly from 09:00 New York time when the morning has the turn (it sends
    only if it can claim the day, which the morning has done by then on any
    morning it ran); "dry" otherwise - the plan, no claim, no mail."""
    if whose_turn(sender, value):
        return "send"
    if sender == "nightly" and hour >= STAND_IN_FROM_HOUR:
        return "stand-in"
    return "dry"


# THE DAY THE SWITCH IS TURNED ON IS NO ALARM (review, 2026-12-14). Turned on
# after that morning's digest.yml runs, they did dry runs (the switch was off
# when they ran), and the nightly rightly stands in: no trigger broke. A
# digest.yml run that day that SUCCEEDED was such a dry run: a sending one
# succeeds only after claiming the day or finding it claimed, and then the
# nightly cannot stand in (a claim nobody could settle fails the morning's
# run). So the stand-in asks GitHub once (morning_ran_dry) and, when one is
# listed, says so in a notice; refresh.yml's alarm step reads the same answer
# (the step output morning_dry) and opens no issue, so the two never disagree.
MORNING_WORKFLOW = "digest.yml"
SWITCHED_ON = "the switch was turned on after this morning's run; nothing is wrong"


def morning_ran_dry(day: str, cwd=ROOT) -> "bool | None":
    """Whether GitHub lists a MORNING_WORKFLOW run created on `day` in New
    York that succeeded (`gh run list`, with the workflow's token in GH_TOKEN
    and `actions: read`): True when it does, False when it lists none, None
    when it cannot say (no gh, no token, no answer). NEVER RAISES: the send
    step must not fail over a question it asks only to choose its words, and
    a None gets the warning, as a False does.

    THE DAY IS NEW YORK'S (review, 2026-12-14). GitHub reads a bare
    `--created <date>` as a UTC day, so a digest.yml run that succeeded after
    19:00 (EST) or 20:00 (EDT) the evening before passed for this morning's
    dry run and hid a real warning. The query names New York's day with its
    own offsets, and each run listed is held to it again here (created that
    New York day, and succeeded), whatever GitHub made of the range."""
    try:
        from zoneinfo import ZoneInfo
        ny, on = ZoneInfo("America/New_York"), dt.date.fromisoformat(day)
        span = "..".join(dt.datetime.combine(on, t, ny).isoformat()
                         for t in (dt.time(0, 0, 0), dt.time(23, 59, 59)))
        r = subprocess.run(["gh", "run", "list", "--workflow", MORNING_WORKFLOW, "--created", span,
                            "--status", "success", "--json", "createdAt,conclusion"],
                           cwd=str(cwd), capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError, ValueError, LookupError, ImportError):
        return None
    if r.returncode != 0:
        return None
    try:
        runs = [(dt.datetime.fromisoformat(str(x["createdAt"]).replace("Z", "+00:00"))
                 .astimezone(ny).date(), x.get("conclusion")) for x in json.loads(r.stdout)]
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    return any(d == on and c == "success" for d, c in runs)


def eastern_now() -> dt.datetime:
    """Now in New York, whatever the machine's clock says: its date is the day
    a subscriber reads the digest on, so the day the cadence and the claim are
    about. Both workflows set TZ=America/New_York as well."""
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York"))
    except Exception:                                          # noqa: BLE001
        return dt.datetime.now()


def _git(args: list, cwd, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                          text=True, timeout=timeout)


def _said(r: subprocess.CompletedProcess) -> str:
    """git's last line, with any credentials in an address taken out: the
    Actions log is public."""
    tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
    return re.sub(r"//[^/@\s]+@", "//", tail[0])[:200]


def remote_tag(name: str, cwd=ROOT, remote: str = "origin") -> "tuple[bool, str]":
    """(could we ask, the object id the remote holds for refs/tags/<name>, or ""
    when it holds none)."""
    ref = f"refs/tags/{name}"
    try:
        r = _git(["ls-remote", remote, ref], cwd)
    except (OSError, subprocess.SubprocessError):
        return False, ""
    if r.returncode != 0:
        return False, ""
    for line in r.stdout.splitlines():
        oid, _, got = line.partition("\t")
        if got.strip() == ref:              # not the peeled "^{}" line
            return True, oid.strip()
    return True, ""


# HOW OFTEN THE CLAIM ASKS BEFORE IT SAYS IT CANNOT TELL (review, 2026-12-14).
# One `git ls-remote` or one push that GitHub dropped made the whole day
# unclaimable: the morning sent nothing, and the nightly failed daily-refresh
# and with it the night's role review. Each look at the remote and the tag's
# push now get CLAIM_TRIES tries, CLAIM_WAITS seconds apart. Retrying is safe
# both ways: a look reads, and the push sends the SAME tag object every time,
# so a push that landed and lost its answer says "up to date" the second time.
CLAIM_TRIES = 3
CLAIM_WAITS = (5, 15)           # seconds before the second try, and the third


def _pause(tried: int) -> None:
    time.sleep(CLAIM_WAITS[min(tried, len(CLAIM_WAITS)) - 1])


def _look(name: str, cwd, remote: str) -> "tuple[bool, str]":
    """remote_tag, asked up to CLAIM_TRIES times before "could not ask"."""
    for tried in range(CLAIM_TRIES):
        if tried:
            _pause(tried)
        asked, held = remote_tag(name, cwd, remote)
        if asked:
            return True, held
    return False, ""


def claim_day(day: str, note: str, cwd=ROOT, remote: str = "origin") -> "tuple[bool | None, str]":
    """Claim `day`'s digests for this run: (True, why) only for the one run
    whose tag the remote holds; (False, why) when another run claimed it;
    (None, why) when we could not tell, and then nobody may send on our say.

    A GIT TAG IS THE LOCK BECAUSE CREATING A REF IS A COMPARE-AND-SET. The
    push asks GitHub to create refs/tags/digests/<day> where none exists; if
    one does, git refuses without --force (never given here), and GitHub's
    ref update is atomic, so of two runs racing only one push lands. The tag
    is ANNOTATED with this run's id and a random nonce, so two runs at the
    same commit make two different objects: a lightweight tag at one commit
    would push as "up to date" for both, and both would send. After the push
    the remote is read back, and only the run that finds its own object there
    has claimed.

    WHY NOT KV OR A FILE ON MAIN. Cloudflare KV has no compare-and-set and is
    eventually consistent for up to a minute, so two runs can both read
    "unsent" and both write "sent". A file committed to main must join the
    govtech-dock-data concurrency group (check_data_writers_are_serialised),
    where a digest would queue for hours behind a running refresh and be
    CANCELLED as a pending run by the next data job that queues; it would
    also start a Pages build every weekday. A tag is in git and public like
    such a file, commits nothing to main, and builds nothing.

    THE CLAIM COMES BEFORE THE FIRST MAIL, so a run that dies half-way leaves
    the day claimed and nobody finishes it: the subscribers it never reached
    keep their last_sent, and their roles ride into the next digest (rule 3).
    Never two is the side to fail on; a day late is not a day lost.

    EVERY ASK IS TRIED CLAIM_TRIES TIMES before the answer is None, and what
    the caller does with a None is its own rule (main: the morning and a
    nightly standing in send nothing; the nightly on its own turn sends
    anyway, as it did before the claim existed)."""
    name = CLAIM_PREFIX + day
    asked, held = _look(name, cwd, remote)
    if not asked:
        return None, f"could not ask {remote} whether {day} is claimed ({CLAIM_TRIES} tries)"
    if held:
        return False, f"tag {name} already exists ({held[:12]})"
    msg = f"Alert digests for {day}: {note}\n\nnonce {uuid.uuid4().hex}"
    try:
        # unsigned whatever the machine's git says: a signing prompt would hang
        made = _git(["-c", "tag.gpgSign=false", "tag", "-a", "-f", "-m", msg, name, "HEAD"], cwd)
        if made.returncode != 0:
            return None, f"could not make tag {name} (is a git identity set?): {_said(made)}"
        mine = _git(["rev-parse", f"refs/tags/{name}"], cwd).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"git failed: {type(exc).__name__}"
    why = "no push was tried"
    for tried in range(CLAIM_TRIES):
        if tried:
            _pause(tried)
        try:
            # NEVER --force: a tag that exists is refused, and that refusal IS the lock
            pushed = _git(["push", "--porcelain", remote, f"refs/tags/{name}:refs/tags/{name}"],
                          cwd, timeout=120)
            said = f"git exit {pushed.returncode}: {_said(pushed)}"
        except (OSError, subprocess.SubprocessError) as exc:
            said = f"git failed: {type(exc).__name__}"
        asked, held = _look(name, cwd, remote)
        if asked and held:
            if mine and held == mine:
                return True, f"claimed with tag {name} ({mine[:12]})"
            return False, f"another run claimed {day} first ({held[:12]})"
        why = (f"pushed tag {name} ({said}) and could not read it back" if not asked
               else f"the tag did not reach {remote} ({said})")
    return None, f"{why}; {CLAIM_TRIES} tries, so nobody can say this run holds the day"


def _tell_the_workflow(key: str, value: str) -> None:
    """A step output (`steps.<id>.outputs.<key>`), when run by Actions. One
    line, whatever `value` holds: a line break would end it and start another
    output."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"{key}={' '.join(str(value).split())}\n")


def label(key: str) -> str:
    """sub:Ab3x... - the first four characters of the subscription's KV key.

    THE LOG IS PUBLIC. This used to print j****@gmail.com on the assumption
    that the Actions log stayed private; the repository is public, so its logs
    are too. One letter plus the domain plus "61 new govtech roles" names a
    person job hunting at a small agency, which is the one question this site
    must never answer about somebody (launch audit, 2026-10-06). Four
    characters of a 256-bit random token identify nobody and leave 232 bits
    unguessed, and they are exactly what the KV dashboard needs to find the key
    when an at-risk subscriber's last_sent has to be advanced by hand."""
    return f"{key[:8]}..."


class KVUnreadable(RuntimeError):
    """The list of keys could not be read from Cloudflare KV, after KV_TRIES
    tries of a page (or one refusal that asking again would not change). The
    message says what Cloudflare answered."""


KV_TRIES = 3


class KV:
    def __init__(self, account: str, namespace: str, token: str):
        self.base = f"{CF}/accounts/{account}/storage/kv/namespaces/{namespace}"
        self.h = {"authorization": f"Bearer {token}"}

    def keys(self, prefix: str) -> list[str]:
        """Every key under `prefix`, a page of 1,000 at a time. Raises
        KVUnreadable, saying why, when a page cannot be read.

        RETRIED, AS get AND put ARE (review, 2026-12-14). It called
        raise_for_status() on the first answer, so one 503 or one dropped
        connection from Cloudflare raised out of main() before anybody was
        served, and the nightly's send step failed daily-refresh, which
        role-review.yml waits on. Each page gets KV_TRIES tries, a second and
        then two apart: a 401 (put's docstring says why a 401 is asked again),
        a 429, a 5xx, a connection that never answered and an answer that is
        not the list are asked again; any other refusal (a 403, a 404) is not,
        since asking again changes nothing. A list cut short is never handed
        back: half the subscribers served and the rest silently skipped is
        worse than nobody served and every one of them told."""
        out, cursor = [], None
        while True:
            p = {"prefix": prefix, "limit": 1000}
            if cursor:
                p["cursor"] = cursor
            names, cursor = self._keys_page(p)
            out += names
            if not cursor:
                return out

    def _keys_page(self, params: dict) -> "tuple[list[str], str | None]":
        """One page of keys and the cursor to the next: KV_TRIES tries."""
        why, tried = "no attempt was made", 0
        for attempt in range(KV_TRIES):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            tried += 1
            try:
                r = requests.get(f"{self.base}/keys", headers=self.h, params=params, timeout=30)
            except requests.RequestException as exc:
                why = type(exc).__name__
                continue
            if not r.ok:
                why = f"HTTP {r.status_code}"
                if r.status_code in (401, 429) or r.status_code >= 500:
                    continue
                raise KVUnreadable(f"{why}, which asking again would not change")
            try:
                body = r.json()
                names = [str(k["name"]) for k in (body.get("result") or [])]
                cursor = (body.get("result_info") or {}).get("cursor")
            except (ValueError, TypeError, KeyError, AttributeError):
                why = "an answer that was not the list of keys"
                continue
            return names, (str(cursor) if cursor else None)
        raise KVUnreadable(f"{why} on all {tried} tries")

    def get(self, key: str) -> dict | None:
        r = requests.get(f"{self.base}/values/{key}", headers=self.h, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        try:
            return r.json()
        except ValueError:
            return None

    def put(self, key: str, value: dict) -> bool:
        """Write a subscription back. True on success; NEVER raises.

        IT RETURNS A VERDICT BECAUSE THE CALLER HAS ALREADY SENT THE MAIL.
        `send_mail` has retried and returned True by the time this runs, so an
        exception out of here is not "the write failed" - it is "a person has
        the email and we cannot record that they do". Raising took the whole
        run down mid-loop on 2026-09-10, which is two separate harms: every
        subscriber after that one in the list got nothing and was never told,
        and `last_sent` stayed stale so the same window would send again.

        RETRIED ON 401, WHICH LOOKS WRONG AND IS NOT. A 401 is normally a real
        auth failure and retrying it is pointless. The one this exists for was
        transient: the same CF_API_TOKEN worked on 09-09 and again on 09-11,
        and failed once in between. Two more attempts cost two seconds and
        would have saved that run. A token that is genuinely revoked still
        fails all three and is reported.
        """
        # AND IT SAYS WHY IT GAVE UP. The retry branch below used to `continue`
        # without recording anything, so exhausting all three attempts
        # returned False having printed nothing at all. The 2026-09-17 run
        # reported "1 subscriber WERE SENT MAIL that could not be recorded"
        # and gave no reason - and the two reasons want completely different
        # responses: three 401s is a revoked CF_API_TOKEN, three 503s is
        # Cloudflare being down and worth simply re-running. The docstring
        # above reasons explicitly about which status it saw, which is only
        # possible if the status is reported.
        why = "no attempt was made"
        for attempt in range(3):
            try:
                r = requests.put(f"{self.base}/values/{key}", headers=self.h,
                                 timeout=30,
                                 files={"value": (None, json.dumps(value)),
                                        "metadata": (None, "{}")})
                if r.ok:
                    return True
                if r.status_code in (401, 429) or r.status_code >= 500:
                    why = f"HTTP {r.status_code} on all attempts"
                    time.sleep(2 ** attempt)
                    continue
                print(f"    KV refused the write: {r.status_code}", flush=True)
                return False
            except requests.RequestException as exc:
                why = f"{type(exc).__name__} on all attempts"
                print(f"    KV {type(exc).__name__}", flush=True)
                time.sleep(2 ** attempt)
        print(f"    KV write gave up after 3 attempts: {why}", flush=True)
        return False

    def get_or_none(self, key: str) -> tuple[dict | None, bool]:
        """(subscription, could_we_read_it). A read we could not make is not
        an empty subscription: returning None for both would silently skip a
        real subscriber and count them as "nothing to send"."""
        for attempt in range(3):
            try:
                return self.get(key), True
            except requests.RequestException:
                time.sleep(2 ** attempt)
            except Exception:
                time.sleep(2 ** attempt)
        return None, False


def unsubscribe_headers(token: str) -> dict:
    """RFC 8058 one-click unsubscribe: BOTH headers, or a mail client shows no
    button. Only List-Unsubscribe-Post was ever sent - half of the pair - and
    the endpoint took only JSON, so Gmail and Yahoo offered no unsubscribe and
    people reached for "report spam" instead (launch audit, 2026-10-06).
    functions/api/alerts.js answers the form POST a mail client makes."""
    return {"List-Unsubscribe": f"<{brand.SITE}/api/alerts?t={token}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


def send_mail(key: str, to: str, subject: str, text: str, html: str,
              unsubscribe: str | None = None) -> bool:
    """Send one mail. `unsubscribe` is the subscription token for a digest;
    mail that is not to a list (the claim welcome) carries no unsubscribe."""
    payload = {"from": FROM, "to": [to], "subject": subject, "text": text, "html": html}
    if unsubscribe:
        payload["headers"] = unsubscribe_headers(unsubscribe)
    for attempt in range(3):
        try:
            r = requests.post("https://api.resend.com/emails", timeout=30,
                              headers={"authorization": f"Bearer {key}"},
                              json=payload)
            if r.ok:
                return True
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            print(f"    refused: {r.status_code}", flush=True)
            return False
        except requests.RequestException as exc:
            print(f"    {type(exc).__name__}", flush=True)
            time.sleep(2 ** attempt)
    return False


def kv_trouble(sender: "str | None", send: bool, kinds: list, said: str) -> int:
    """The exit code of a run that met subscriptions it could not list, read
    or record (`kinds`, any of "keys", "at_risk", "unreadable"), after it
    served everybody it could; `said` is what happened and what to do, in
    plain words.

    THE NIGHTLY NEVER FAILS OVER THEM (review, 2026-12-14). It exited 1, and
    role-review.yml then ran only after a daily-refresh that SUCCEEDED, so one
    Cloudflare blip on one subscription cost the night's role review and its
    quick rebuild, as an unsettled claim did before it (it runs after a failed
    one too since 2026-12-31; a red nightly still mails a failure that is none). So, by who asked:
      - the nightly, sending or standing in: a ::warning:: on the run, and the
        step outputs digest_trouble (the kinds, comma-joined) and digest_said
        (`said`), which refresh.yml's alarm step puts in the run's summary and
        on the one issue assigned to the owner ("The alert digests need a
        look"); exit 0;
      - the nightly's dry run, and the morning's (before MORNING_DIGESTS is
        1, a weekend): exit 0. It mailed nobody, so nothing is at stake;
      - the morning on its turn: exit 1, as before. digest.yml is the
        morning's own workflow, which nothing waits on, so going red is how
        GitHub mails the owner;
      - A PERSON (no --sender), dry run or --send: exit 1. A person is
        watching, and the dry run is what they asked for: digest-check.yml
        ("who would be mailed", Actions, by hand) finished GREEN when the
        list could not be read at all (a revoked CF_API_TOKEN answers /keys
        with a 403) from 8de68e8b until review 2026-12-14, so the check said
        nothing about the one thing it is run to see."""
    if not kinds:
        return 0
    if sender == "nightly" and send:
        print(f"::warning::{said}", flush=True)
        _tell_the_workflow("digest_trouble", ",".join(kinds))
        _tell_the_workflow("digest_said", said)
        return 0
    if sender and not send:
        print("A dry run mailed nobody, so this fails nothing.", flush=True)
        return 0
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true",
                    help="actually send. Without it this is a dry run.")
    ap.add_argument("--today", help="pretend today is this date")
    ap.add_argument("--sender", choices=list(SENDERS),
                    help="the scheduled job asking (refresh.yml: nightly, digest.yml: "
                         "morning). It sends only on its turn (MORNING_DIGESTS) and "
                         "only after claiming the day; a person's run leaves it off.")
    a = ap.parse_args()

    need = ["CF_ACCOUNT_ID", "CF_KV_NAMESPACE_ID", "CF_API_TOKEN"]
    missing = [n for n in need if not os.environ.get(n)]
    if missing:
        print(f"alerts not configured (missing {', '.join(missing)}) - nothing to do")
        return 0
    now = eastern_now()
    today = dt.date.fromisoformat(a.today) if a.today else now.date()
    role = "send" if a.send else "dry"
    if a.send and a.sender:
        role = role_of(a.sender, os.environ.get(SWITCH), now.hour)
        if role == "dry":
            other = ("the morning job (digest.yml)" if a.sender == "nightly"
                     else "the nightly (refresh.yml)")
            print(f"{a.sender}: not this job's turn to send ({SWITCH} is "
                  f"{os.environ.get(SWITCH)!r}); {other} sends. A dry run instead.", flush=True)
        elif role == "stand-in":
            print(f"nightly: the morning job sends ({SWITCH} is {os.environ.get(SWITCH)!r}); "
                  f"this run sends only if no morning run claimed {today}.", flush=True)
    if a.sender and role != "dry" and \
            not any(digest.cadence_runs_today(c, today) for c in digest.CADENCE_DAYS):
        # nothing can go out (no cadence runs at a weekend), so nothing is claimed
        print(f"no digest goes out on a {today.strftime('%A')}. A dry run instead.", flush=True)
        role = "dry"
    send = role != "dry"
    resend = os.environ.get("RESEND_KEY")
    if send and not resend:
        print("RESEND_KEY missing; refusing to run a send")
        return 1

    kv = KV(os.environ["CF_ACCOUNT_ID"], os.environ["CF_KV_NAMESPACE_ID"],
            os.environ["CF_API_TOKEN"])
    board = json.loads((ROOT / "data" / "board.json").read_text())
    # the night this board was crawled: the window's last night, and what
    # last_sent records (digest.board_through)
    through = digest.board_through(board)
    if role == "stand-in":
        # WHAT THIS MORNING WOULD HAVE SENT, AND NO MORE: the roles through last
        # night. Tonight's go out tomorrow morning, as they would have.
        through = min(through or today, today - dt.timedelta(days=1))

    try:
        tokens = kv.keys("sub:")
    except KVUnreadable as exc:
        # NOBODY WAS READ, SO NOBODY WAS MAILED AND NOTHING WAS CLAIMED (the
        # claim comes after the list): every last_sent stands, and each
        # subscriber's roles ride into their next digest (rule 3).
        # STANDING IN, THE DAY MAY BE SENT ALREADY (review, 2026-12-14): the
        # list is read before the claim, so on the usual stand-in day the
        # morning has claimed and sent it, and "nobody was sent a digest"
        # told the owner's issue a loss that did not happen.
        if role == "stand-in":
            what = (f"The nightly, standing in for the morning job, could not read the list of alert "
                    f"subscriptions from Cloudflare KV ({exc}), so it claimed nothing and sent nothing. "
                    f"If the morning job sent {today}'s digests, nothing is lost; if it did not, that "
                    f"day's roles go out in each subscriber's next digest.")
        elif send and a.sender == "morning":
            # THE FALLBACK RUN MAY COME AFTER A MORNING THAT SENT (review, 2026-12-15):
            # digest.yml's 12:17 UTC schedule runs every weekday after the Worker's
            # 06:30 run, normally only to find the day claimed, and it reads the
            # list before it looks at the claim, so "nobody was sent" could be false.
            what = (f"This morning run could not read the list of alert subscriptions: it could not "
                    f"be read from Cloudflare KV ({exc}), so it claimed nothing and sent nothing. If an earlier "
                    f"morning run sent {today}'s digests, nothing is lost; if none did, that day's "
                    f"roles go out in each subscriber's next digest.")
        elif send:
            what = (f"The list of alert subscriptions could not be read from Cloudflare KV ({exc}): "
                    f"nobody was sent a digest for {today}"
                    + (" and the day was not claimed" if a.sender else "")
                    + ", so every subscriber's roles go out in their next digest.")
        else:
            what = (f"The list of alert subscriptions could not be read from Cloudflare KV ({exc}), "
                    f"so this dry run cannot say who would be mailed for {today} (it mails nobody).")
        said = (f"{what} If it happens again, check the repository secret CF_API_TOKEN (a 401 or "
                f"a 403 says it is wrong or revoked) or Cloudflare's status.")
        print(f"\n{said}", file=sys.stderr)
        return kv_trouble(a.sender, send, ["keys"], said)
    print(f"{len(tokens)} subscriptions, {today} ({today.strftime('%A')}), "
          f"roles through {through or 'the newest on the board'}"
          + ("" if send else "  [DRY RUN - no mail will be sent]"), flush=True)
    if send and a.sender:
        claimed, why = claim_day(
            today.isoformat(),
            f"{a.sender} run {os.environ.get('GITHUB_RUN_ID', 'outside Actions')}"
            f" (attempt {os.environ.get('GITHUB_RUN_ATTEMPT', '1')}), roles through {through}"
            + (", standing in for the morning" if role == "stand-in" else ""))
        # A CLAIM NOBODY COULD SETTLE (claim_day has tried three times) is the
        # sender's own rule, and the nightly's NEVER FAILS ITS RUN (review,
        # 2026-12-14): role-review.yml then ran only after a daily-refresh that
        # succeeded, so a red nightly cost the night's role review as well (not
        # since 2026-12-31; a red nightly still mails a failure that is none).
        if claimed is None and a.sender == "nightly" and role == "send":
            # BEFORE THE MORNING IS LIVE the nightly sends, as it did every
            # weekday before the claim existed (owner's rule for the move): no
            # other job sends while MORNING_DIGESTS is off, so the lock has
            # nothing to hold yet, and a tag ruleset or a GitHub outage must
            # not cost subscribers their day.
            print(f"::warning::Could not claim {today}'s alert digests ({why}). The morning "
                  f"job is not sending ({SWITCH} is {os.environ.get(SWITCH)!r}), so the nightly "
                  f"sends them anyway, as it did before the claim existed.", flush=True)
            _tell_the_workflow("claim_trouble", "sent")
        elif claimed is None and a.sender == "nightly":
            # STANDING IN, THE LOCK HOLDS: the morning may have sent them, and
            # two digests in a day is the side not to fail on. Last night's
            # roles wait for the next digest. Said, not failed.
            print(f"::warning::Could not claim {today}'s alert digests ({why}), so the nightly "
                  f"did not stand in for the morning: a morning run may have sent them. If "
                  f"none did, those roles go out in the next digest.", flush=True)
            _tell_the_workflow("claim_trouble", "held")
            return 0
        elif claimed is None:
            # the morning's own workflow, which nothing waits on: fail it, so
            # the owner is mailed that a weekday morning sent nothing
            print(f"COULD NOT CLAIM {today}: {why}. Nothing was sent; the roles wait for "
                  f"the next digest.", file=sys.stderr)
            return 1
        elif not claimed:
            print(f"{today}'s digests are another run's ({why}). Nothing sent by this one."
                  + (" The morning sent them, as it should." if role == "stand-in" else ""))
            return 0
        else:
            print(f"{today}: {why}", flush=True)
            _tell_the_workflow("claimed", "1")
        if role == "stand-in":
            dry = morning_ran_dry(today.isoformat())
            if dry:
                # THE SWITCH WAS TURNED ON AFTER THIS MORNING'S DRY RUN: nothing broke
                print(f"::notice::{today}: this morning's alert digest run ({MORNING_WORKFLOW}) was a "
                      f"dry run, because {SWITCH} was not yet 1 when it ran, so the nightly is sending "
                      f"the day's digests (roles through {through}): {SWITCHED_ON}.", flush=True)
                _tell_the_workflow("morning_dry", "1")
            else:
                # LOUD: a morning run should have sent, and the trigger and its
                # fallback both missed the weekday (or GitHub could not say)
                print(f"::warning::No morning run claimed {today}'s alert digests, so the nightly "
                      f"is sending them (roles through {through}). Check digest.yml's runs and the "
                      f"Worker sledjobs-digest-clock (deploy/digest-cron/README.md)."
                      + (" GitHub could not say whether this morning's runs were dry runs."
                         if dry is None else ""), flush=True)
            _tell_the_workflow("stood_in", "1")

    sent = skipped = failed = 0
    unreadable = 0
    # SENT, BUT NOT RECORDED. The one state the old code could not represent:
    # the mail left and `last_sent` could not be written. Those subscribers may
    # receive the same window again, and the run must say so by name.
    at_risk: list[str] = []
    for key in tokens:
        sub, could_read = kv.get_or_none(key)
        if not could_read:
            # A SUBSCRIBER WE COULD NOT READ IS NOT A SUBSCRIBER WITH NOTHING
            # TO SEND. Skipping is the safe side - no mail goes out on prefs
            # and a last_sent we do not have - but it is a skip somebody has to
            # know happened, not a silent `continue`.
            unreadable += 1
            print(f"  [unreadable subscription - skipped, not 'nothing to send']",
                  flush=True)
            continue
        if not sub or not sub.get("email"):
            continue
        who = label(key)
        if not sub.get("confirmed"):
            skipped += 1
            continue
        s = dict(sub.get("prefs") or {})
        s["last_sent"] = sub.get("last_sent")
        s["token"] = key[4:]
        d = digest.build(board, s, today, through=through)
        if not d["send"]:
            print(f"  {who}: {d['why']}", flush=True)
            skipped += 1
            continue
        subject, text, html = digest.render(d, s, board)
        print(f"  {who}: {subject}", flush=True)
        if not send:
            continue
        if send_mail(resend, sub["email"], subject, text, html, unsubscribe=key[4:]):
            sent += 1
            # THE BOARD'S NIGHT, not the day it was sent: the next digest starts
            # the night after the last one this mail carried (board_through).
            # The nightly sends the board it built that evening, so the two
            # are the same date there, as they always were.
            sub["last_sent"] = (through or today).isoformat()
            # ONLY AFTER THE MAIL ACTUALLY LEFT - and the count above is
            # incremented BEFORE this, because it counts mail that left, which
            # is now true whatever the write does next.
            if not kv.put(key, sub):
                at_risk.append(who)
        else:
            failed += 1

    print(f"\n{sent} sent, {skipped} skipped, {failed} failed"
          + (f", {unreadable} unreadable" if unreadable else "")
          + ("" if send else "  (dry run)"))
    kinds, said = [], []
    if at_risk:
        # NAMED AND LOUD - after everybody has been served. These people have
        # the email; we could not record that they do, so the next digest that
        # clears their volume floor will send the same window again. There is
        # nowhere safe to write this down: CI is ephemeral, and no address or
        # token may enter a tracked file. Saying it plainly is the honest
        # limit, and the SAME words reach the owner's issue (kv_trouble): the
        # 2026-09-17 run said them only in a log.
        what = (f"{len(at_risk)} subscriber(s) WERE SENT MAIL that could not be "
                f"recorded: {', '.join(at_risk)}")
        todo = ("Their last_sent is stale, so the next digest clearing their floor "
                "repeats this window. Re-running send_digests.py or the nightly does "
                "NOT fix it - it would send again. Advance last_sent in KV by hand, or "
                "accept the repeat.")
        print(f"\n{what}", file=sys.stderr)
        print(f"  {todo}", file=sys.stderr)
        kinds.append("at_risk")
        said.append(f"Some subscribers may get a repeat in their next digest. {what} (the first "
                    f"characters of each KV key, which the KV dashboard finds). {todo}")
    if unreadable:
        print(f"\n{unreadable} subscription(s) could not be READ and got "
              f"nothing. That is a fact about the KV API today, not about "
              f"whether they had roles waiting.", file=sys.stderr)
        kinds.append("unreadable")
        said.append(f"{unreadable} subscription(s) could not be read from Cloudflare KV (three "
                    f"tries each) and were skipped: they got no digest for {today}, and their roles "
                    f"go out in their next one (their last_sent did not move). Nothing to do unless "
                    f"it happens again; then check Cloudflare's status, or the repository secret "
                    f"CF_API_TOKEN.")
    # A FAILED SEND IS STILL NOT A BROKEN BUILD - the roles carry to the next
    # digest, which is what `failed` counts and why it is not here. A send we
    # could not RECORD is different: nothing carries it, and a person has to
    # know. Same for a subscriber we could not read at all. Whether the run
    # FAILS over them is kv_trouble's rule: never the nightly, never a scheduled
    # dry run; always a person, whose dry run is digest-check.yml.
    return kv_trouble(a.sender, send, kinds, " ".join(said))


if __name__ == "__main__":
    raise SystemExit(main())
