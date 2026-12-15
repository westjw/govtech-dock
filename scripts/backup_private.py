#!/usr/bin/env python3
"""The private backup: alert subscriptions, claims and saved roles, copied
from Cloudflare onto the owner's Mac every night (owner, 2026-12-14: "Your
Mac (nightly export, never in the public repo)").

    python3 scripts/backup_private.py --save-token   # once: the token, from the clipboard
    python3 scripts/backup_private.py --check        # can the token read both? writes nothing
    python3 scripts/backup_private.py                # tonight's copy; keeps the last 14 nights
    python3 scripts/backup_private.py --accept-fall  # tonight's copy, and a fall in it is real
    python3 scripts/backup_private.py --restore-kit NIGHT_FOLDER
                                                     # the files that put records back
                                                     # (DEPLOY.md §3h, RESTORE)

WHY IT EXISTS. Subscriptions and claims live in the ALERTS KV namespace and
saved roles in the D1 database bound as DB. KV has no undo: a namespace
emptied by a bad deploy or a wrong command is gone. D1 has Time Travel, but
only for 30 days on Workers Paid (7 on Free), and it rolls the WHOLE database
back. Nothing else held a copy (launch audit, 2026-12-11).

WHAT IS COPIED. The KV records under KV_PREFIXES (subscriptions, the address
index that finds one, claims and what hangs off them) and the D1 tables in
D1_COLUMNS (saved_roles, saved_owners). Rate counters and caps are not: they
expire within a day, and putting them back would only refuse people again.
Every other prefix is COUNTED, by name, so a new durable record shows up in
the log instead of being left out without a word.

WHERE IT GOES. ~/Library/Application Support/sledjobs-private-backup/<date>/
by default (folders 700, files 600, a 'night' a folder). Not ~/Documents,
which on this Mac is iCloud's "Desktop & Documents" folder, so a copy there
would leave the Mac - the reason Job Hunter's backups moved out of it too
(legal audit, 2026-11-22). It refuses a destination:
  - inside ANY git work tree, this one or another (a .git anywhere above it):
    the repository is public, and one `git add -A` would publish every
    subscriber. .gitignore carries a second lock for a copy dragged in by hand;
  - inside a synced folder (iCloud Drive, ~/Library/CloudStorage, or a folder
    macOS hands to a file provider, as it does ~/Documents and ~/Desktop here);
  - that already holds other things (no marker file of ours): pruning removes
    date-named folders, and must only ever remove its own.

WHAT IT NEVER DOES.
  - Print a record. The log says counts, prefixes and table names; never a
    key, a value, an address, a token or a row. A failed request is named by
    its status and Cloudflare's numeric code, never by an exception's text or
    Cloudflare's words: requests puts the URL in its exceptions, a KV value's
    URL carries the key, and for a subscription the key IS the subscriber's
    credential.
  - Write anything when a read failed. Everything is read into memory first;
    a failure exits non-zero (2), writes no night and prunes nothing, so a
    week of failures still leaves the last good nights.
  - Prune away the last night that held the records. A read that WORKS can
    still find an emptied namespace, and that night is written like any
    other; but when it LACKS a share of the very records the night before
    held (subscriptions, the address index, claims, saved roles, each judged
    by its own keys, so new sign-ups never stand in for lost ones; never a
    record that carries an expiration, as an unconfirmed sign-up or claim
    does, since lapsing is what it is for), it exits
    4, and the night before the fall is pinned: kept outside the --keep
    window, named in a WARNING every night, until a night holds three
    quarters of its records again. Fourteen empty nights do not push it out,
    and a wipe in two steps pins the night before the first. While a night
    is pinned, tonight is ALSO measured against the newest night, by the
    records it holds that no pinned night does (sign-ups since the fall): if
    max(10, half) of one kind of those go too, that night is pinned as well
    (a few unsubscribes among a handful of new sign-ups are not a fall, so a
    second wipe of fewer than 10 is not caught), and each pinned night is let
    go only when a night holds its records again. When the fall
    is real (a purge, say), one run with --accept-fall makes that night the
    one the next are measured against. A slow loss, each night below the
    thresholds, is not caught (DEPLOY.md §3h). A second run on the same day
    is held to the same rule against the copy it would replace: if it lacks
    that copy's records, that copy stays and the run writes nothing.
  - Hold a token that can write. It reads ~/.config/sledjobs/cf_backup_token,
    an API token with Workers KV Storage: Read and D1: Read on this account
    only; the ids it needs are in ~/.config/sledjobs/cf_backup.json, which
    holds nothing secret. Restoring is wrangler, signed in as the owner.

Exit codes: 0 done; 1 refused (setup, token, destination); 2 could not read
from Cloudflare; 3 could not write the copy; 4 written, but it lacks records an
earlier night held (that night is kept), or not written, because an earlier run
tonight holds records this one lacks (that copy is kept whole).
"""
from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
CF = "https://api.cloudflare.com/client/v4"
AGENT = "govtech-dock/1.0 private-backup (+https://github.com/westjw/govtech-dock)"

KEEP = 14
# A FALL IS WHICH RECORDS ARE GONE, NEVER HOW MANY ARE LEFT (review,
# 2026-12-14: by counts, 21 new sign-ups after a wipe of 42 made a night
# "full" again and the last copy of the 42 was pruned with exit 0). Each
# watched set is a KV prefix's record names or a D1 table's primary keys.
# Tonight fell when it lacks at least max(floor, share) of the keys the
# reference night held in any one set: (3, a quarter) for most, (10, half) for
# saved roles, which people unsave all the time and whose tombstones go at 90
# days. Claim proposals (90 days) and release tombstones (400 days) expire by
# design, so they are copied and not watched.
# NOR IS ANY RECORD THAT CARRIES AN EXPIRATION, whatever its prefix (third
# review, 2026-12-14): an unconfirmed subscription and its address key lapse
# after a week (alerts.js PENDING_TTL, both keys at one absolute time), an
# unconfirmed claim after 30 days (claim.js), and KV's key listing gives each
# its `expiration`, which the copy keeps. Watched, every lapse was a fall, and
# since a lapsed record never comes back the pin was never let go: exit 4
# every night, and every real wipe after it looked like that false alarm.
# Confirming rewrites both with no expiration, so from that night they are
# watched like any other.
FALL_WATCH = ("sub", "em", "claim", "claimco")
FALL_RULE = (3, 0.25)
FALL_RULES = {"D1 saved_roles": (10, 0.50)}
# While a night is pinned, the newest night is judged on the records no pinned
# night holds (the sign-ups since the fall), and those fall only at max(10,
# half) of a set (fourth review, 2026-12-14): a handful of recent sign-ups met
# (3, a quarter) with ordinary unsubscribes, which never come back, so that
# night was pinned for good. A second wipe of fewer than 10 is not caught.
SINCE_FALL_RULE = (10, 0.50)
# A fall pins the night before it, and that night is kept past --keep until a
# later night holds this share of ITS keys again in every set (keys it never
# held do not count), or the owner runs --accept-fall.
HOLD_AGAIN = 0.75
MARKER = ".sledjobs-private-backup"
# Every file this writes ends .private.json or .private.sql, and .gitignore
# ignores both anywhere in the tree (check_a_private_backup_cannot_be_committed).
KV_FILE = "kv.private.json"
D1_FILE = "d1.private.json"
SUMMARY_FILE = "summary.private.json"
RESTORE_DIR = "restore"
RESTORE_KV = "restore-kv.private.json"
RESTORE_D1 = "restore-d1.private.sql"
NIGHT = re.compile(r"\d{4}-\d{2}-\d{2}")

# The KV records worth keeping, by the prefix before the first ':' of the key
# (functions/api/alerts.js, functions/_mail.js, functions/api/claim.js).
KV_PREFIXES = {
    "sub": "alert subscriptions (address, settings, the saved-role sync)",
    "em": "the address-hash index that finds a subscription",
    "claim": "claim records",
    "claimco": "the claims each company holds",
    "claimrel": "released claims, which the nightly claim sync reports",
    "claimprop": "claimants' proposed edits waiting for a person",
}
# The D1 tables, their columns, and the key that orders them for paging
# (functions/api/saved.js SCHEMA). saved_cas is always empty, by design.
D1_COLUMNS = {
    "saved_roles": ("owner", "id", "item", "saved_at", "removed_at"),
    "saved_owners": ("owner", "v", "day", "writes"),
}
D1_KEYS = {"saved_roles": ("owner", "id"), "saved_owners": ("owner",)}
# A restore makes the tables first if they are not there, exactly as
# saved.js makes them on first use. selftest holds the two copies equal.
D1_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS saved_roles (
     owner TEXT NOT NULL,
     id TEXT NOT NULL,
     item TEXT,
     saved_at TEXT,
     removed_at TEXT,
     PRIMARY KEY (owner, id))""",
    """CREATE TABLE IF NOT EXISTS saved_owners (
     owner TEXT PRIMARY KEY,
     v INTEGER NOT NULL,
     day TEXT NOT NULL,
     writes INTEGER NOT NULL)""",
)
PAGE = 500

KV_NEED = "Account > Workers KV Storage > Read"
D1_NEED = "Account > D1 > Read"
ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CONFIG_EXAMPLE = ('{"account_id": "<32 hex>", "kv_namespace_id": "<the ALERTS namespace id>", '
                  '"d1_database_id": "<the sledjobs database id>"}')


class Refused(Exception):
    """A setup problem this script will not work around (exit 1)."""


class Unreadable(Exception):
    """Cloudflare could not be read (exit 2). The message is ours, never a record."""


def config_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".config" / "sledjobs"


def default_dest() -> pathlib.Path:
    return pathlib.Path.home() / "Library" / "Application Support" / "sledjobs-private-backup"


# ---- where it may write ------------------------------------------------------------

def git_tree_above(path: pathlib.Path) -> pathlib.Path | None:
    """The work tree `path` sits in, or None. A worktree's .git is a file, so
    either kind counts; this checkout counts even without one (a copy)."""
    path = pathlib.Path(os.path.abspath(path))
    try:
        path = path.resolve()
    except OSError:
        pass
    if path == ROOT or ROOT in path.parents:
        return ROOT
    for d in (path, *path.parents):
        if os.path.lexists(d / ".git"):
            return d
    return None


def _provider_attr(path: pathlib.Path) -> bool:
    """True when macOS hands `path` to a file provider (iCloud's Desktop &
    Documents, and the like). Read with the system's own xattr tool, since
    Python on macOS has no getxattr; elsewhere there is no such thing."""
    if sys.platform != "darwin" or not os.path.exists("/usr/bin/xattr"):
        return False
    try:
        got = subprocess.run(["/usr/bin/xattr", str(path)], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return "com.apple.file-provider-domain-id" in (got.stdout or "")


def synced_folder(path: pathlib.Path, provider=_provider_attr) -> str | None:
    """Why `path` would leave the Mac, or None. Judged where it really is, so
    a symlink into iCloud Drive is iCloud Drive."""
    home = pathlib.Path.home()
    p = pathlib.Path(os.path.abspath(path))
    try:
        p = p.resolve()
    except OSError:
        pass
    for cloud in (home / "Library" / "Mobile Documents", home / "Library" / "CloudStorage"):
        cloud = pathlib.Path(os.path.realpath(cloud))
        if p == cloud or cloud in p.parents:
            return f"it is inside {cloud}, which syncs off this Mac"
    for d in (p, *p.parents):
        if d.exists() and provider(d):
            return f"{d} is synced off this Mac by a file provider (iCloud, for one)"
    return None


def check_dest(dest, provider=_provider_attr) -> pathlib.Path:
    """The backup folder, checked but not made."""
    p = pathlib.Path(os.path.abspath(pathlib.Path(dest).expanduser()))
    tree = git_tree_above(p)
    if tree is not None:
        raise Refused(f"{p} is inside a git work tree ({tree}). The backup holds every "
                      f"subscriber's address and token; it never goes where a commit can reach. "
                      f"Give a folder outside every repository.")
    why = synced_folder(p, provider)
    if why:
        raise Refused(f"{p} would not stay on this Mac: {why}. Give a local folder "
                      f"(the default is {default_dest()}).")
    if os.path.lexists(p) and not p.is_dir():
        raise Refused(f"{p} is not a folder")
    if p.is_dir() and not (p / MARKER).exists() and any(p.iterdir()):
        raise Refused(f"{p} already holds other things. The backup prunes date-named folders "
                      f"in its own folder, so it only works in an empty or new one.")
    return p


def make_private_dir(p: pathlib.Path) -> None:
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(p, 0o700)


def write_private(path: pathlib.Path, text: str) -> None:
    """A new file, readable by the owner alone, on disk before it returns."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as f:           # one os.write may write only part of it
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o600)


def prepare_root(p: pathlib.Path) -> None:
    make_private_dir(p)
    if not (p / MARKER).exists():
        write_private(p / MARKER, "SLED JOBS private backup (scripts/backup_private.py). "
                                  "Private: never copy it into a repository.\n")


# ---- the token and the ids -------------------------------------------------------------

def token_problem(t: str) -> str | None:
    """What is wrong with a token, in words that never quote it."""
    if not t:
        return "is empty"
    if any(c.isspace() for c in t):
        return (f"has a space or a line break inside it ({len(t)} characters): copy the "
                f"token again, alone")
    if not all(33 <= ord(c) < 127 for c in t):
        return "holds characters no Cloudflare API token has"
    if not 30 <= len(t) <= 200:
        return f"is {len(t)} characters long, which no Cloudflare API token is"
    return None


def read_token(path) -> str:
    p = pathlib.Path(path).expanduser()
    if not p.is_file():
        raise Refused(f"no token at {p}. Make the read-only token (DEPLOY.md §3h), copy it, "
                      f"then run: python3 scripts/backup_private.py --save-token")
    if git_tree_above(p) is not None:
        raise Refused(f"the token file {p} is inside a git work tree; keep it in {config_dir()}")
    mode = p.stat().st_mode & 0o777
    if mode & 0o077:
        raise Refused(f"{p} can be read by other users of this Mac (mode {mode:o}). "
                      f"Run: chmod 600 '{p}'")
    t = p.read_text(errors="replace").strip()
    bad = token_problem(t)
    if bad:
        raise Refused(f"the token in {p} {bad}")
    return t


def read_config(path) -> dict:
    p = pathlib.Path(path).expanduser()
    if not p.is_file():
        raise Refused(f"no settings at {p}. It holds three ids, none of them secret "
                      f"(DEPLOY.md §3h): {CONFIG_EXAMPLE}")
    try:
        cfg = json.loads(p.read_text())
    except ValueError:
        raise Refused(f"{p} is not JSON. It should read: {CONFIG_EXAMPLE}") from None
    if not isinstance(cfg, dict):
        raise Refused(f"{p} should be one object: {CONFIG_EXAMPLE}")
    out = {}
    for field in ("account_id", "kv_namespace_id", "d1_database_id"):
        v = str(cfg.get(field) or "").strip().lower()
        if not ID.fullmatch(v):
            raise Refused(f"{field} in {p} is missing or is not a Cloudflare id")
        out[field] = v
    return out


def _clipboard() -> str:
    if sys.platform != "darwin":
        raise Refused(f"no clipboard reader here. Write the token to "
                      f"{config_dir() / 'cf_backup_token'} yourself, one line, then chmod 600 it")
    got = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=10)
    return got.stdout or ""


def save_token(path, paste=_clipboard) -> int:
    """The token, from the clipboard into a file only the owner can read.

    THE CLIPBOARD, NOT A PROMPT: llm.py --save-key's reason, unchanged (a
    prompt driven by a Run button swallows the next command as the secret),
    and the token never appears in a command or in shell history."""
    p = pathlib.Path(path).expanduser()
    if git_tree_above(p) is not None:
        raise Refused(f"{p} is inside a git work tree; keep the token in {config_dir()}")
    t = (paste() or "").strip()
    if not t:
        print("the clipboard is empty. Copy the token, then run this again.", file=sys.stderr)
        return 1
    bad = token_problem(t)
    if bad:
        print(f"NOT STORED - what the clipboard holds {bad}", file=sys.stderr)
        return 1
    make_private_dir(p.parent)
    tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}")
    write_private(tmp, t + "\n")
    os.replace(tmp, p)
    print(f"stored in {p} (readable by you alone, outside every repository)")
    print("the clipboard still holds it - copy something else over it.")
    print("next: python3 scripts/backup_private.py --check")
    return 0


# ---- Cloudflare ----------------------------------------------------------------------------

def _requests_http(method, url, *, headers, params=None, json_body=None):
    import requests
    r = requests.request(method, url, headers=headers, params=params, json=json_body, timeout=60)
    return r.status_code, r.content, r.headers


def _codes(content) -> str:
    """Cloudflare's numeric error codes, and never its words: an error's text
    can quote what it was handed (a key, a value, a query), and the codes
    are what its documentation is searched by."""
    try:
        doc = json.loads(content)
        errs = [e for e in doc.get("errors") or [] if isinstance(e, dict)]
    except (ValueError, TypeError, AttributeError):
        return ""
    bits = [str(e["code"]) for e in errs[:3] if isinstance(e.get("code"), int)]
    return f" (Cloudflare code {', '.join(bits)})" if bits else ""


def _retry_after(headers) -> int:
    for name in ("Retry-After", "retry-after"):
        try:
            v = (headers or {}).get(name)
        except AttributeError:
            v = None
        if v and str(v).strip().isdigit():
            return int(str(v).strip())
    return 60


class Cloudflare:
    WAITS = (2, 10, 30, 60, 120)

    def __init__(self, account: str, token: str, http=None, sleep=time.sleep):
        self.base = f"{CF}/accounts/{account}"
        self.h = {"authorization": f"Bearer {token}", "user-agent": AGENT}
        self.http = http or _requests_http
        self.sleep = sleep

    def call(self, method: str, path: str, what: str, need: str, thing: str, *,
             params=None, body=None, raw=False, missing_ok=False):
        """One request, retried on 429 and 5xx; what went wrong is said in
        our own words, by status and Cloudflare's numeric code."""
        why = "no attempt was made"
        for attempt in range(len(self.WAITS) + 1):
            status, headers = None, {}
            try:
                status, content, headers = self.http(method, self.base + path, headers=self.h,
                                                     params=params, json_body=body)
            except Exception as e:   # noqa: BLE001 - its text can hold the URL, and so a key
                why = f"no answer ({type(e).__name__})"
            else:
                if status == 404 and missing_ok:
                    return None
                if 200 <= status < 300:
                    if raw:
                        return content
                    try:
                        doc = json.loads(content)
                    except (ValueError, TypeError):
                        raise Unreadable(f"{what}: Cloudflare answered HTTP {status} with "
                                         f"something that is not JSON") from None
                    if not isinstance(doc, dict) or doc.get("success") is False:
                        raise Unreadable(f"{what}: Cloudflare said the request failed"
                                         f"{_codes(content)}")
                    return doc
                why = f"HTTP {status}{_codes(content)}"
                if status in (401, 403):
                    raise Unreadable(f"{what}: {why}. The token was refused: it needs {need} "
                                     f"on this account (DEPLOY.md §3h)")
                if status == 404:
                    raise Unreadable(f"{what}: {why}. Cloudflare knows no such {thing} on this "
                                     f"account: check the ids in {config_dir() / 'cf_backup.json'}")
                if status != 429 and status < 500:
                    raise Unreadable(f"{what}: {why}")
            if attempt < len(self.WAITS):
                wait = self.WAITS[attempt]
                if status == 429:
                    wait = max(wait, _retry_after(headers))
                self.sleep(min(wait, 300))
        raise Unreadable(f"{what}: gave up after {len(self.WAITS) + 1} tries; the last was {why}")


def prefix_of(name: str) -> str:
    return name.split(":", 1)[0] if ":" in name else "(no prefix)"


def shown(prefix: str) -> str:
    """A prefix as the log may print it: a short lowercase word, or '(other)'."""
    return prefix if prefix in KV_PREFIXES or re.fullmatch(r"[a-z_]{1,16}|\(no prefix\)", prefix) \
        else "(other)"


def kv_keys(cf: Cloudflare, ns: str, limit: int = 1000) -> list[dict]:
    out, cursor, seen = [], None, set()
    while True:
        params = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        doc = cf.call("GET", f"/storage/kv/namespaces/{ns}/keys", "listing the KV keys",
                      KV_NEED, "KV namespace", params=params)
        page = doc.get("result")
        if not isinstance(page, list):
            raise Unreadable("listing the KV keys: Cloudflare's answer held no list")
        out += [k for k in page if isinstance(k, dict) and isinstance(k.get("name"), str)]
        cursor = (doc.get("result_info") or {}).get("cursor")
        if not cursor or limit < 1000:
            return out
        if cursor in seen:
            raise Unreadable("listing the KV keys: Cloudflare handed back a page it had "
                             "already given; the list cannot be trusted whole")
        seen.add(cursor)


def export_kv(cf: Cloudflare, ns: str):
    """(records in wrangler's bulk format, counts kept, counts left out, gone)."""
    records, kept, left, gone = [], collections.Counter(), collections.Counter(), 0
    for k in kv_keys(cf, ns):
        name = k["name"]
        p = prefix_of(name)
        if p not in KV_PREFIXES:
            left[shown(p)] += 1
            continue
        raw = cf.call("GET", f"/storage/kv/namespaces/{ns}/values/"
                             f"{urllib.parse.quote(name, safe='')}",
                      "reading a KV record", KV_NEED, "KV namespace",
                      raw=True, missing_ok=True)
        if raw is None:              # deleted between the list and the read
            gone += 1
            continue
        rec = {"key": name}
        try:
            rec["value"] = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            rec["value"] = base64.b64encode(bytes(raw)).decode("ascii")
            rec["base64"] = True
        if isinstance(k.get("expiration"), int):
            rec["expiration"] = k["expiration"]
        if isinstance(k.get("metadata"), dict) and k["metadata"]:
            rec["metadata"] = k["metadata"]
        records.append(rec)
        kept[p] += 1
    return records, kept, left, gone


def d1_query(cf: Cloudflare, db: str, sql: str, params: list, what: str) -> list[dict]:
    doc = cf.call("POST", f"/d1/database/{db}/query", what, D1_NEED, "D1 database",
                  body={"sql": sql, "params": params})
    res = doc.get("result")
    if not (isinstance(res, list) and res and isinstance(res[0], dict)
            and res[0].get("success") is not False and isinstance(res[0].get("results"), list)):
        raise Unreadable(f"{what}: Cloudflare's answer held no rows")
    return [r for r in res[0]["results"] if isinstance(r, dict)]


def d1_tables(cf: Cloudflare, db: str) -> set:
    """Which of the saved-role tables exist: saved.js makes them on first use."""
    names = list(D1_COLUMNS)
    return {r.get("name") for r in d1_query(
        cf, db, "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
                f"({', '.join('?' * len(names))})", names, "listing the D1 tables")}


def export_d1(cf: Cloudflare, db: str) -> dict:
    """{table: rows, or None when saved.js has not made the table yet}."""
    have = d1_tables(cf, db)
    out: dict = {}
    for table, cols in D1_COLUMNS.items():
        if table not in have:
            out[table] = None
            continue
        keys, rows, after = D1_KEYS[table], [], None
        while True:
            where, params = "", []
            if after is not None:
                if len(keys) == 1:
                    where, params = f" WHERE {keys[0]} > ?", [after[0]]
                else:
                    where = f" WHERE {keys[0]} > ? OR ({keys[0]} = ? AND {keys[1]} > ?)"
                    params = [after[0], after[0], after[1]]
            page = d1_query(cf, db, f"SELECT {', '.join(cols)} FROM {table}{where} "
                                    f"ORDER BY {', '.join(keys)} LIMIT {PAGE}",
                            params, f"reading D1 table {table}")
            rows += [{c: r.get(c) for c in cols} for r in page]
            if len(page) < PAGE:
                break
            nxt = tuple(page[-1].get(k) for k in keys)
            if None in nxt or nxt == after:
                raise Unreadable(f"reading D1 table {table}: the pages did not move on; "
                                 f"the copy would not be whole")
            after = nxt
        out[table] = rows
    return out


# ---- the nights ------------------------------------------------------------------------------

def nights(root: pathlib.Path) -> list[pathlib.Path]:
    """This folder's nights, newest first: real folders named for a real date."""
    out = []
    for d in root.iterdir():
        if d.is_symlink() or not d.is_dir() or not NIGHT.fullmatch(d.name):
            continue
        try:
            dt.date.fromisoformat(d.name)
        except ValueError:
            continue
        out.append(d)
    return sorted(out, key=lambda d: d.name, reverse=True)


def summary_of(night: pathlib.Path) -> dict | None:
    try:
        s = json.loads((night / SUMMARY_FILE).read_text())
    except (OSError, ValueError):
        return None
    return s if isinstance(s, dict) else None


def lasting(r: dict) -> bool:
    """A KV record that stays until something deletes it. One whose listing
    carried an expiration (export_kv keeps it as `expiration`) lapses by
    design, and its going is never a loss."""
    return "expiration" not in r


def watched_keys(records, tables) -> dict[str, set] | None:
    """Each watched set's keys: a lasting KV record's name under a watched
    prefix, a D1 table's primary keys (a table not made yet holds none). None
    for a copy that does not read as one. They stay in memory; the log only
    ever counts them."""
    if not isinstance(records, list) or not isinstance(tables, dict):
        return None
    out: dict[str, set] = {f"KV {p}": set() for p in FALL_WATCH}
    for r in records:
        if isinstance(r, dict) and isinstance(r.get("key"), str) \
                and prefix_of(r["key"]) in FALL_WATCH and lasting(r):
            out[f"KV {prefix_of(r['key'])}"].add(r["key"])
    for t, keys in D1_KEYS.items():
        rows = tables.get(t) or []
        if not isinstance(rows, list):
            return None
        out[f"D1 {t}"] = {json.dumps([row.get(k) for k in keys]) for row in rows
                          if isinstance(row, dict)}
    return out


def night_keys(night: pathlib.Path) -> dict[str, set] | None:
    """The watched keys a night's own copy holds, read from its files."""
    if night.is_symlink() or not night.is_dir():
        return None
    try:
        return watched_keys(json.loads((night / KV_FILE).read_text()),
                            json.loads((night / D1_FILE).read_text()))
    except (OSError, ValueError):
        return None


def pins_named(s: dict, night: str, tonight: str) -> list[str]:
    """The nights a night's summary names as pinned, oldest first: earlier
    nights than it, never tonight's. A single name (the first version wrote
    one) reads as a list of one."""
    got = s.get("pinned")
    got = [got] if isinstance(got, str) else got
    if not isinstance(got, list):
        return []
    return sorted({p for p in got if isinstance(p, str) and NIGHT.fullmatch(p)
                   and p < night and p != tonight})


def references(root: pathlib.Path, tonight: str) -> list[tuple[pathlib.Path, dict, bool]]:
    """[(night, its keys, pinned)] that tonight is measured against, oldest first.

    THE PINNED NIGHTS while a fall is held: the ones the newest night names,
    the first of them the night before the FIRST fall, so a wipe in two steps
    is measured from where it started. With none, the newest night that did
    not fall. A night that fell but names no readable pin is passed over; so
    is tonight's own folder, an earlier run of tonight, except for the pins
    it names or a fall it accepted (the owner's word stands for the rest of
    the night).

    AND THE NEWEST NIGHT, ALWAYS (third review, 2026-12-14): while a pin was
    held, tonight was measured against the pinned night alone, so records
    first copied after it, which no pinned night holds, could all go again
    unseen; once the owner restored the pinned night the pin let go, and the
    last copy of the newer records aged out. backup() measures each night
    here by the records it holds that no older one here holds."""
    found, latest = None, None
    for d in nights(root):
        s = summary_of(d) or {}
        mine = d.name == tonight and not s.get("accepted_fall")
        if latest is None and not mine:
            keys = night_keys(d)
            if keys is not None:
                latest = (d, keys, False)
        if found is not None:
            if latest is not None:
                break
            continue
        named = pins_named(s, d.name, tonight)
        if named:
            got = [(root / p, night_keys(root / p), True) for p in named]
            got = [g for g in got if g[1] is not None]
            if got:
                found = got
            continue
        if s.get("fell") or mine:
            continue
        keys = night_keys(d)
        if keys is not None:
            found = [(d, keys, False)]
    out = list(found or [])
    if latest is not None and latest[0].name not in {d.name for d, _, _ in out}:
        out.append(latest)
    return sorted(out, key=lambda r: r[0].name)


def fallen(now: dict[str, set], before: dict[str, set],
           since: bool = False) -> list[tuple[str, int, int]]:
    """(set, keys `before` held, how many of them `now` lacks) for each set
    `now` lacks at least max(floor, share) of. New keys never make up for
    missing ones. `since`: `before` is the records since an open fall,
    held to SINCE_FALL_RULE where it is the stricter."""
    out = []
    for name, had in before.items():
        lacks = len(had - now.get(name, set()))
        floor, share = FALL_RULES.get(name, FALL_RULE)
        if since:
            floor, share = max(floor, SINCE_FALL_RULE[0]), max(share, SINCE_FALL_RULE[1])
        if lacks and lacks >= floor and lacks >= share * len(had):
            out.append((name, len(had), lacks))
    return out


def held_again(now: dict[str, set], pinned: dict[str, set]) -> bool:
    """Does `now` hold HOLD_AGAIN of the pinned night's own keys in every set?"""
    return all(len(had & now.get(name, set())) >= HOLD_AGAIN * len(had)
               for name, had in pinned.items())


def short_of(now: dict[str, set], before: dict[str, set], sets, known=None) -> str:
    """'KV sub 0 of its 42 (and 21 new)' for each set named: counts only. New
    is what neither `before` nor `known` (older nights) holds."""
    bits = []
    for name in sets:
        had, got = before.get(name, set()), now.get(name, set())
        new = len(got - had - (known or {}).get(name, set()))
        bits.append(f"{name} {len(had & got)} of its {len(had)}"
                    + (f" (and {new} new)" if new else ""))
    return ", ".join(bits)


def judge(now: dict[str, set], refs) -> list[dict]:
    """Each reference night, oldest first, judged by its OWN records: those
    it holds that no older reference holds (all of them, for the oldest).
    'short' when tonight is a fall against them, or, for a pinned night,
    does not yet hold three quarters of them again. A later night's own
    records are only ever the ones an earlier night did not hold, so it never
    pins again what an earlier pin keeps (a wipe in two steps), and one wiped
    again is not let go because tonight holds what the earlier night held.
    The newest night, judged after a pinned one, falls by SINCE_FALL_RULE."""
    out, older = [], {}
    for d, keys, was in refs:
        own = {k: v - older.get(k, set()) for k, v in keys.items()}
        fall = fallen(now, own, since=not was and any(j["was"] for j in out))
        out.append({"night": d.name, "own": own, "was": was, "fall": fall,
                    "over": [j["night"] for j in out], "older": dict(older),
                    "short": bool(fall) or (was and not held_again(now, own))})
        for k, v in keys.items():
            older[k] = older.get(k, set()) | v
    return out


def and_list(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def clear_leftovers(root: pathlib.Path) -> None:
    """A run that died mid-write leaves a dot-folder of its own; it holds
    private records and is never a night, so it goes."""
    for d in root.iterdir():
        if d.name.startswith(".") and re.fullmatch(r"\.\d{4}-\d{2}-\d{2}\.(partial|replaced)-\d+",
                                                   d.name) and not d.is_symlink():
            shutil.rmtree(d, ignore_errors=True)


def write_night(root: pathlib.Path, night: str, files: dict[str, str]) -> pathlib.Path:
    """The night's folder, whole or not at all (a dot-folder renamed into place)."""
    tmp = root / f".{night}.partial-{os.getpid()}"
    make_private_dir(tmp)
    for name, text in files.items():
        write_private(tmp / name, text)
    final = root / night
    if os.path.lexists(final):
        if final.is_symlink() or not final.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
            raise Refused(f"something that is not a night's folder sits at {final}")
        old = root / f".{night}.replaced-{os.getpid()}"
        os.rename(final, old)
        os.rename(tmp, final)
        shutil.rmtree(old, ignore_errors=True)
    else:
        os.rename(tmp, final)
    return final


def prune(root: pathlib.Path, keep: int, tonight: str, pinned=()) -> list[str]:
    """The nights past the newest `keep`, but never tonight's and never one
    `pinned`: a night holding records the nights since have lost."""
    gone = []
    for d in nights(root)[keep:]:
        if d.name == tonight or d.name in pinned:
            continue
        shutil.rmtree(d)
        gone.append(d.name)
    return gone


def counted(c: collections.Counter) -> str:
    return ", ".join(f"{k} {n}" for k, n in sorted(c.items())) or "none"


def backup(cfg: dict, token: str, root: pathlib.Path, keep: int, today: dt.date,
           http=None, sleep=time.sleep, accept_fall: bool = False) -> int:
    cf = Cloudflare(cfg["account_id"], token, http, sleep)
    # EVERYTHING IS READ BEFORE ANYTHING IS WRITTEN: a failure below raises
    # out of here with no night written and nothing pruned.
    records, kept, left, gone = export_kv(cf, cfg["kv_namespace_id"])
    tables = export_d1(cf, cfg["d1_database_id"])
    night = today.isoformat()
    stamp = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    d1_rows = sum(len(r) for r in tables.values() if r)
    summary = {"night": night, "read_at": stamp, "kv_records": len(records),
               "kv_by_prefix": dict(sorted(kept.items())), "kv_left_out": dict(sorted(left.items())),
               "d1_rows": d1_rows,
               "d1_by_table": {t: (None if r is None else len(r)) for t, r in tables.items()}}
    prepare_root(root)
    clear_leftovers(root)
    # A NIGHT THAT READ AN EMPTIED NAMESPACE IS STILL A NIGHT: it is written,
    # since it is what Cloudflare holds. What it may not do is push the last
    # night that held the records out of the window, a night at a time, until
    # none is left. Judged by WHICH keys are gone, so new ones never hide a loss.
    now = watched_keys(records, tables)

    def counts():
        print(f"  KV: {len(records)} records ({counted(kept)})"
              + (f"; {gone} deleted while it read" if gone else ""))
        print(f"  KV left out (counters and caps, or a prefix this does not know): "
              f"{counted(left)}")
        print("  D1: " + ", ".join(f"{t} {'not made yet' if r is None else f'{len(r)} rows'}"
                                   for t, r in tables.items()))

    # A SECOND RUN TONIGHT REPLACES THE FIRST ONE'S FOLDER, so it is measured
    # against that folder before anything else (review, 2026-12-14: an emptied
    # re-run after a wipe overwrote it, and it may be the only night that held
    # the records). If it would be a fall, the earlier copy stays whole and
    # this run writes and prunes nothing; tomorrow's night is judged as usual.
    again = (root / night).is_dir()
    earlier = night_keys(root / night)
    same_day = fallen(now, earlier) if earlier is not None else []
    if same_day and not accept_fall:
        print(f"{stamp} backup_private: {night} was written by an earlier run tonight and is "
              f"NOT replaced")
        counts()
        print(f"  WARNING: this run lacks records that the earlier copy of {night} holds: "
              f"{short_of(now, earlier, [k for k, _, _ in same_day])}.")
        print(f"  That copy is kept and this run's is not written; nothing was pruned. If "
              f"something was lost, restore from {night} (DEPLOY.md §3h). If the fall is real, "
              f"run again with --accept-fall.")
        return 4
    # MEASURED AGAINST EVERY PINNED NIGHT AND THE NEWEST ONE (references()),
    # each by the records it holds that no older one of them holds. A night is
    # kept past --keep while tonight falls short of it, and so is every older
    # one of them, since a later night's own records are counted apart from
    # theirs: let an earlier one go, and the later one's count would take in
    # what tonight holds again and pass with its own records lost.
    judged = judge(now, references(root, night))
    last = max((i for i, j in enumerate(judged) if j["short"]), default=-1)
    pinned = [] if accept_fall else [j["night"] for j in judged[:last + 1]]
    released = [] if accept_fall else [j["night"] for j in judged
                                       if j["was"] and j["night"] not in pinned]
    accepted = accept_fall and bool(last >= 0 or any(j["was"] for j in judged) or same_day)
    fell = []
    for j in judged:
        fell += [k for k, _, _ in j["fall"] if k not in fell]
    summary["measured_against"] = [j["night"] for j in judged]
    summary["fell"] = [] if accept_fall else fell
    summary["pinned"] = pinned
    if accepted:
        summary["accepted_fall"] = True
    try:
        where = write_night(root, night, {
            KV_FILE: json.dumps(records, ensure_ascii=False, indent=1) + "\n",
            D1_FILE: json.dumps(tables, ensure_ascii=False, indent=1) + "\n",
            SUMMARY_FILE: json.dumps(summary, indent=1) + "\n"})
    except OSError as e:
        clear_leftovers(root)
        print(f"backup_private: could not write tonight's copy under {root}: "
              f"{e.strerror or type(e).__name__}. Nothing was pruned.", file=sys.stderr)
        return 3
    removed = prune(root, keep, night, pinned)
    print(f"{stamp} backup_private: {night} written to {where}"
          + (" (it replaced an earlier copy of tonight)" if again else ""))
    counts()
    many = len(pinned) > 1
    print(f"  nights on this Mac: {len(nights(root))} (keeping {keep}"
          + (f", and {and_list(pinned)}, the last night{'s' if many else ''} that held the "
             f"records" if pinned else "") + ")"
          + (f"; removed {', '.join(sorted(removed))}" if removed else ""))
    if accepted:
        print("  the fall was accepted (--accept-fall): tonight is the night the next are "
              "measured against, and no night is kept past --keep for it.")
    for n in released:
        print(f"  tonight holds the records of {n} again; it is kept no longer than --keep says.")
    if pinned:
        warned = []
        for j in judged[:last + 1]:
            if not j["short"]:
                continue
            warned.append(j["night"])
            gone = {k for k, _, _ in j["fall"]}
            short = [k for k, had in j["own"].items()
                     if k in gone or len(had & now.get(k, set())) < HOLD_AGAIN * len(had)]
            over = f" and {and_list(j['over'])} did not" if j["over"] else ""
            print(f"  WARNING: tonight lacks records that {j['night']} held{over}: "
                  f"{short_of(now, j['own'], short, j['older'])}.")
        held = [n for n in pinned if n not in warned]
        each = "each one's" if many else "its"
        print(f"  {and_list(pinned)} {'are' if many else 'is'} kept, whatever --keep says, until "
              f"a night holds three quarters of {each} records again in every kind (new ones "
              f"do not count"
              + (f"; a later night's are those an earlier one did not hold, so "
                 f"{and_list(held)} {'stay' if len(held) > 1 else 'stays'} kept while a later "
                 f"one is, though tonight is not short of {'them' if len(held) > 1 else 'it'}"
                 if held else "")
              + "). If something was lost, restore from "
              + ("it" if not many else warned[0] if len(warned) == 1 else
                 f"{and_list(warned)}, oldest first for KV and newest first for D1")
              + " (DEPLOY.md §3h). If the fall is real, run once with --accept-fall.")
        return 4
    return 0


def check(cfg: dict, token: str, http=None, sleep=time.sleep) -> int:
    """Can the token read both? One page of KV keys and the D1 table list; writes nothing."""
    cf = Cloudflare(cfg["account_id"], token, http, sleep)
    kv_keys(cf, cfg["kv_namespace_id"], limit=10)
    print("KV: the token can read the ALERTS namespace")
    have = d1_tables(cf, cfg["d1_database_id"])
    print(f"D1: the token can read the database ({len(have)} of {len(D1_COLUMNS)} "
          f"saved-role tables made so far)")
    return 0


# ---- putting it back -------------------------------------------------------------------------

def sql_literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    s = str(v)
    if "\x00" in s:
        raise ValueError("a NUL character cannot be written as an SQL literal")
    return "'" + s.replace("'", "''") + "'"


def d1_restore_sql(tables: dict, night: str) -> tuple[str, collections.Counter]:
    """SQL that puts back MISSING rows and never overwrites one: a row there
    now is newer than the backup's, so ON CONFLICT DO NOTHING. Every owner's
    version moves on, so a page that read before the restore reads again
    (saved.js's compare-and-set) instead of writing over it."""
    lines = [f"-- SLED JOBS saved roles from the private backup of {night}.",
             "-- Puts back rows that are missing; leaves every row already there alone.",
             *(" ".join(s.split()) + ";" for s in D1_SCHEMA)]
    n = collections.Counter()
    for table, cols in D1_COLUMNS.items():
        for row in tables.get(table) or []:
            try:
                vals = [row.get(c) for c in cols]
                if table == "saved_owners":
                    vals[1] = int(vals[1] or 0) + 1
                lits = ", ".join(sql_literal(v) for v in vals)
            except (ValueError, TypeError):
                n[f"{table} skipped"] += 1
                continue
            if table == "saved_owners":
                tail = "ON CONFLICT (owner) DO UPDATE SET v = saved_owners.v + 1"
            else:
                tail = f"ON CONFLICT ({', '.join(D1_KEYS[table])}) DO NOTHING"
            lines.append(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({lits}) {tail};")
            n[table] += 1
    return "\n".join(lines) + "\n", n


def restore_kit(night_dir, prefixes: list[str] | None, now: float, cfg: dict | None) -> int:
    night = pathlib.Path(os.path.abspath(pathlib.Path(night_dir).expanduser()))
    if not (night / KV_FILE).is_file() or not (night / D1_FILE).is_file():
        raise Refused(f"{night} is not a night of the private backup (no {KV_FILE} and {D1_FILE})")
    if git_tree_above(night) is not None:
        raise Refused(f"{night} is inside a git work tree; a backup never is")
    unknown = sorted(set(prefixes or []) - set(KV_PREFIXES))
    if unknown:
        raise Refused(f"--prefix {', '.join(unknown)}: the backup holds only "
                      f"{', '.join(sorted(KV_PREFIXES))}")
    records = json.loads((night / KV_FILE).read_text())
    keep, n = [], collections.Counter()
    for r in records:
        p = prefix_of(str(r.get("key", "")))
        if prefixes and p not in prefixes:
            n["not asked for"] += 1
            continue
        # wrangler (and the API) refuse an expiration less than a minute
        # ahead, and one refusal fails the whole bulk write: what has expired
        # since, or is about to, stays expired
        if isinstance(r.get("expiration"), int) and r["expiration"] < now + 600:
            n["expired since"] += 1
            continue
        keep.append({k: r[k] for k in ("key", "value", "expiration", "metadata", "base64")
                     if k in r})
        n["to put back"] += 1
    sql, rows = d1_restore_sql(json.loads((night / D1_FILE).read_text()), night.name)
    out = night / RESTORE_DIR
    make_private_dir(out)
    for name, text in ((RESTORE_KV, json.dumps(keep, ensure_ascii=False, indent=1) + "\n"),
                       (RESTORE_D1, sql)):
        if os.path.lexists(out / name):
            (out / name).unlink()
        write_private(out / name, text)
    ns = (cfg or {}).get("kv_namespace_id") or "<kv_namespace_id>"
    print(f"KV: {n['to put back']} records to put back, {n['expired since']} expired since, "
          f"{n['not asked for']} not asked for")
    print(f"D1: {rows['saved_roles']} saved_roles rows, {rows['saved_owners']} saved_owners rows"
          + ("; skipped " + ", ".join(f"{k} {v}" for k, v in rows.items() if "skipped" in k)
             if any("skipped" in k for k in rows) else ""))
    print("Read DEPLOY.md §3h first: a KV write replaces a record of the same name, and anyone "
          "who stopped their alerts after this night comes back. Then:")
    print(f"  npx wrangler kv bulk put --remote --namespace-id {ns} '{out / RESTORE_KV}'")
    print(f"  npx wrangler d1 execute sledjobs --remote --file '{out / RESTORE_D1}'")
    return 0


# ---- the command ------------------------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Copy subscriptions, claims and saved roles "
                                             "from Cloudflare onto this Mac.")
    ap.add_argument("--dest", default=None, help=f"the backup folder (default {default_dest()})")
    ap.add_argument("--keep", type=int, default=KEEP, help=f"nights kept (default {KEEP})")
    ap.add_argument("--config", default=None,
                    help=f"the ids (default {config_dir() / 'cf_backup.json'})")
    ap.add_argument("--token-file", default=None,
                    help=f"the read-only token (default {config_dir() / 'cf_backup_token'})")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true",
                      help="say whether the token can read both, and write nothing")
    what.add_argument("--save-token", action="store_true",
                      help="store the token on the clipboard in the token file")
    what.add_argument("--restore-kit", metavar="NIGHT_FOLDER",
                      help="write the files that put a night's records back")
    ap.add_argument("--prefix", action="append", choices=sorted(KV_PREFIXES),
                    help="with --restore-kit: only these KV prefixes (repeatable)")
    ap.add_argument("--accept-fall", action="store_true",
                    help="tonight lacks records an earlier night held, and that is real: "
                         "measure the next nights against it, and stop keeping the old one")
    return ap


def main(argv=None, *, http=None, sleep=time.sleep, today: dt.date | None = None,
         provider=_provider_attr, paste=_clipboard, now: float | None = None) -> int:
    os.umask(0o077)
    a = parser().parse_args(argv)
    token_file = pathlib.Path(a.token_file).expanduser() if a.token_file \
        else config_dir() / "cf_backup_token"
    config = pathlib.Path(a.config).expanduser() if a.config else config_dir() / "cf_backup.json"
    try:
        if a.save_token:
            return save_token(token_file, paste)
        if a.restore_kit:
            try:
                cfg = read_config(config)
            except Refused:
                cfg = None           # the commands it prints then show a placeholder id
            return restore_kit(a.restore_kit, a.prefix, time.time() if now is None else now, cfg)
        if a.keep < 1:
            raise Refused("--keep must be at least 1")
        root = check_dest(a.dest or default_dest(), provider)
        cfg, token = read_config(config), read_token(token_file)
        if a.check:
            return check(cfg, token, http, sleep)
        return backup(cfg, token, root, a.keep, today or dt.date.today(), http, sleep,
                      accept_fall=a.accept_fall)
    except Refused as e:
        print(f"backup_private: refused: {e}", file=sys.stderr)
        return 1
    except Unreadable as e:
        print(f"backup_private: could not read from Cloudflare: {e}. No night was written "
              f"and nothing was pruned.", file=sys.stderr)
        return 2
    except OSError as e:
        # a folder or file this Mac would not let it use; the path is ours, never a record
        print(f"backup_private: could not use {e.filename or 'a file'}: "
              f"{e.strerror or type(e).__name__}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
