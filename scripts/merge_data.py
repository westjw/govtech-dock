#!/usr/bin/env python3
"""Three-way merges of the data files, on PARSED JSON, never on text.

WHY. The desk admin writes companies.json with indent 1 and the nightly
refresh writes it with indent 2, so git sees every line of a 6 MB file change
on both sides and a text merge of the owner's rulings onto the nightly's
hiring refresh is a conflict on every line. Parsed, they almost never touch
the same thing: the nightly changes `hiring` on every company and `ats` on a
few; a person changes posts_at, a name, a parent. On 2026-09-27 the owner's 27
rulings were merged onto four upstream commits exactly this way, by hand, and
checked two independent ways. This module is that hand merge, written down,
so the 15-minute publisher and the nightly's push step can both do it.

THE RULE, per record and per top-level field:
  - a field changed on one side only takes that side's value;
  - a field changed the same way on both sides is fine;
  - a field changed DIFFERENTLY on both sides is a CONFLICT - nothing is
    guessed, the caller stops and a person is told;
  - a record deleted on one side (a merge of duplicates, a demotion) whose
    only change on the other side is in UPSTREAM_ONLY fields is deleted;
    any other change to a record the other side deleted is a conflict;
  - a record added on one side is added.

Serialisation is the caller's: companies.json is committed with indent 2
(what refresh.py writes), decision files with admin.write_atomic's indent 1.
"""
from __future__ import annotations

import json
import re

# What the nightly may change on a record the owner merged away without that
# being a conflict: the daily hiring read and a discovered board. Measured
# over the last 12 commits touching companies.json (2026-09-28): every bot
# refresh changed only `hiring`, discovery only `ats`.
UPSTREAM_ONLY = ("hiring", "ats")

_ABSENT = object()


class Conflict(Exception):
    pass


def _changed_fields(a: dict, b: dict) -> set:
    keys = set(a) | set(b)
    return {k for k in keys if a.get(k, _ABSENT) != b.get(k, _ABSENT)}


def merge_records(base: dict, ours: dict, theirs: dict, *, key: str,
                  deletable: tuple = UPSTREAM_ONLY) -> tuple[dict, list]:
    """Three-way over {id: record}. Returns (merged, conflicts)."""
    merged: dict = {}
    conflicts: list = []
    for rid in list(dict.fromkeys(list(theirs) + list(ours) + list(base))):
        b, o, t = base.get(rid), ours.get(rid), theirs.get(rid)
        if o == t:
            if o is not None:
                merged[rid] = o
            continue
        if b is None:                     # added on one or both sides
            if o is None:
                merged[rid] = t
            elif t is None:
                merged[rid] = o
            else:
                conflicts.append(f"{key}:{rid} added differently on both sides")
                merged[rid] = t
            continue
        if o is None or t is None:        # deleted on one side
            kept, gone_side = (t, "ours") if o is None else (o, "theirs")
            changed = _changed_fields(b, kept) if kept is not None else set()
            if kept is None or changed <= set(deletable):
                continue                  # the deletion stands
            conflicts.append(f"{key}:{rid} deleted by {gone_side} but changed "
                             f"on the other side ({', '.join(sorted(changed))})")
            merged[rid] = kept
            continue
        out = dict(t)
        oc, tc = _changed_fields(b, o), _changed_fields(b, t)
        for f in oc:
            if f in tc and o.get(f, _ABSENT) != t.get(f, _ABSENT):
                conflicts.append(f"{key}:{rid}.{f} changed differently on both sides")
                continue
            if f in o:
                out[f] = o[f]
            else:
                out.pop(f, None)
        merged[rid] = out
    return merged, conflicts


def merge_companies(base: list, ours: list, theirs: list) -> tuple[list, list]:
    """companies.json: a list keyed by id. Upstream's order is kept; a record
    only ours has goes where it sits in ours."""
    B = {c["id"]: c for c in base if isinstance(c, dict) and c.get("id")}
    O = {c["id"]: c for c in ours if isinstance(c, dict) and c.get("id")}
    T = {c["id"]: c for c in theirs if isinstance(c, dict) and c.get("id")}
    merged, conflicts = merge_records(B, O, T, key="companies")
    order = [c["id"] for c in theirs if c.get("id") in merged]
    seen = set(order)
    for c in ours:
        if c.get("id") in merged and c["id"] not in seen:
            order.append(c["id"])
            seen.add(c["id"])
    return [merged[i] for i in order], conflicts


def merge_list_by_id(base: list, ours: list, theirs: list, name: str) -> tuple[list, list]:
    """A list of records with ids (suppliers.json). No field may be deleted
    silently on either side: a deletion only stands against an unchanged
    record."""
    B = {c["id"]: c for c in base if isinstance(c, dict) and c.get("id")}
    O = {c["id"]: c for c in ours if isinstance(c, dict) and c.get("id")}
    T = {c["id"]: c for c in theirs if isinstance(c, dict) and c.get("id")}
    merged, conflicts = merge_records(B, O, T, key=name, deletable=())
    order = [c["id"] for c in theirs if c.get("id") in merged]
    seen = set(order)
    order += [c["id"] for c in ours if c.get("id") in merged and c["id"] not in seen]
    return [merged[i] for i in order], conflicts


def merge_dict(base: dict, ours: dict, theirs: dict, name: str) -> tuple[dict, list]:
    """A decision file keyed by id. One nested level is merged key by key
    (admin_dismissed is {queue: {key: record}})."""
    merged: dict = {}
    conflicts: list = []
    for k in list(dict.fromkeys(list(theirs) + list(ours) + list(base))):
        b, o, t = base.get(k, _ABSENT), ours.get(k, _ABSENT), theirs.get(k, _ABSENT)
        if o == t:
            if o is not _ABSENT:
                merged[k] = o
            continue
        if all(isinstance(x, dict) or x is _ABSENT for x in (b, o, t)) and \
                (isinstance(o, dict) and isinstance(t, dict)) and \
                all(isinstance(v, dict) for v in list(o.values()) + list(t.values())):
            sub, c = merge_records(b if isinstance(b, dict) else {}, o, t, key=f"{name}:{k}",
                                   deletable=())
            merged[k] = sub
            conflicts += c
            continue
        if o == b:
            if t is not _ABSENT:
                merged[k] = t
        elif t == b:
            if o is not _ABSENT:
                merged[k] = o
        else:
            conflicts.append(f"{name}:{k} changed differently on both sides")
            if t is not _ABSENT:
                merged[k] = t
    return merged, conflicts


def merge_keyed_list(base: list, ours: list, theirs: list, keyf, name: str,
                     hide: bool = False) -> tuple[list, list]:
    """A list of records with no id field, keyed by `keyf(record)` (None: no key, and a
    list holding one that changed on both sides is a conflict). Field by field, as
    merge_list_by_id; upstream's order, then ours' new records where they sit. `hide`:
    the key is a name off a web page (maybe a person's), so a conflict names it by the
    first 12 hex of its sha-256 alone - the resolver prints conflicts to a public log."""
    import hashlib
    raw = keyf

    def keyf(r):                                   # noqa: F811 - the hidden key, when asked
        k = raw(r)
        return None if k is None else (hashlib.sha256(repr(k).encode()).hexdigest()[:12] if hide else k)

    def keyed(rows):
        out = {}
        for r in rows or []:
            k = keyf(r) if isinstance(r, dict) else None
            if k is None or k in out:
                return None
            out[k] = r
        return out
    B, O, T = keyed(base), keyed(ours), keyed(theirs)
    if O is None or T is None or B is None:
        return list(theirs), [f"{name}: a record with no key, or a key twice: not merged record by record"]
    merged, conflicts = merge_records(B, O, T, key=name, deletable=())
    order = [keyf(r) for r in theirs if keyf(r) in merged]
    seen = set(order)
    order += [keyf(r) for r in ours if keyf(r) in merged and keyf(r) not in seen]
    return [merged[k] for k in order], conflicts


def merge_with_lists(base: dict, ours: dict, theirs: dict, lists: dict, name: str,
                     drawn: tuple = (), hide: tuple = ()) -> tuple[dict, list]:
    """A dict whose named lists are merged record by record (`lists`: {key: keyf}); its
    other keys by the dict rule, except `drawn` ones (a count or a stamp a program draws
    from the rest), which take ours when both sides changed them: the carried commit's
    program drew them last."""
    out, conflicts = {}, []
    for k in list(dict.fromkeys(list(theirs) + list(ours) + list(base))):
        b, o, t = base.get(k, _ABSENT), ours.get(k, _ABSENT), theirs.get(k, _ABSENT)
        if k in lists and all(isinstance(x, list) or x is _ABSENT for x in (b, o, t)) \
                and o is not _ABSENT and t is not _ABSENT:
            out[k], c = merge_keyed_list(b if isinstance(b, list) else [], o, t, lists[k], f"{name}:{k}",
                                         hide=k in hide)
            conflicts += c
            continue
        if o == t or o == b:
            if t is not _ABSENT:
                out[k] = t
        elif t == b or k in drawn:
            if o is not _ABSENT:
                out[k] = o
        else:
            conflicts.append(f"{name}:{k} changed differently on both sides")
            if t is not _ABSENT:
                out[k] = t
    return out, conflicts


def _norm_name(r: dict):
    n = r.get("name")
    return " ".join(str(n).lower().split()) if n else None


def _read_key(r: dict):
    """A reads-trail record: its floor file and its name, or its name's code (a person's
    record keeps only the code)."""
    who = r.get("name") or r.get("name_sha")
    return (r.get("file"), " ".join(str(who).lower().split())) if who else None


# THE WEEKLY CONFERENCE SCRUB'S FILES, record by record (whole-scrub review,
# 2026-12-17): a live run that took hours lost every write it paid for when the desk
# had committed one conference row, one floor or one read meanwhile, since each of
# these files is one list in a dict, or a list with no ids, and so "changed on both
# sides and not a shape that merges by record". The catalogue by event tag, a staged
# floor by exhibitor name, the reads trail by (floor, name or code), the research
# candidates by name; the date report's confirmations by conference, its drawn counts
# from the carried commit.
def _scrub_shape(path: str, name: str, b, o, t):
    """(merged, conflicts) for a scrub file of a shape it knows, or None."""
    if name == "conferences.json" and isinstance(o, dict) and isinstance(t, dict):
        return merge_with_lists(b if isinstance(b, dict) else {}, o, t,
                                {"conferences": lambda r: r.get("event_tag") or None}, name)
    if name.startswith("exhibitors_") and isinstance(o, dict) and isinstance(t, dict):
        return merge_with_lists(b if isinstance(b, dict) else {}, o, t, {"exhibitors": _norm_name}, name,
                                hide=("exhibitors",))
    if name == "conference_date_report.json" and isinstance(o, dict) and isinstance(t, dict):
        return merge_with_lists(b if isinstance(b, dict) else {}, o, t,
                                {"confirmed": lambda r: r.get("conference") or None,
                                 "stale": lambda r: r.get("conference") or None,
                                 "undated": lambda r: r.get("conference") or None},
                                name, drawn=("generated", "total"))
    if path.startswith("data/conference_intake/reads/") and isinstance(o, list) and isinstance(t, list):
        return merge_keyed_list(b if isinstance(b, list) else [], o, t, _read_key, name, hide=True)
    if name == "govtech_candidates.json" and isinstance(o, list) and isinstance(t, list):
        return merge_keyed_list(b if isinstance(b, list) else [], o, t, _norm_name, name, hide=True)
    return None


def merge_lines(base: list[str], ours: list[str], theirs: list[str]) -> list[str]:
    """An append-only JSONL file (the journal, identity labels): every line
    either side has, once, ordered by the entry's `at` where it has one.
    A line is identified by its whole content."""
    seen: dict = {}
    for line in theirs + ours:
        s = line.strip()
        if s and s not in seen:
            seen[s] = None

    def at(line: str) -> str:
        try:
            return str(json.loads(line).get("at") or "")
        except ValueError:
            return ""
    return sorted(seen, key=at)


# ------------------------------------------------------------------ by file

# Files a build DRAWS. They are never merged: the side that is building takes
# its own, and the publisher's quick rebuild redraws the board afterwards.
# data/whole_reads.json (2026-12-30) is drawn by the crawl alone: the bot's copy
# is that night's read, and the next whole read rewrites it anyway.
GENERATED = ("data/board.json", "data/held_roles.json", "data/removed.json", "data/latest_diff.json",
             "data/render_attempts.json", "data/refresh_render_attempts.json",
             "data/whole_reads.json")
GENERATED_DIRS = ("data/detail/", "data/history/", "data/hiring_history/",
                  "exports/")

# journal.SHAPES files: a record is not one top-level key, so they are merged
# through the journal's own reader and writer.
SHAPED = ("manual.json", "task_notes.json", "submissions.json", "logic_notes.json")


# Crawl records, one per company, that carry the day they were read. Both
# sides reading the same company is not a disagreement: the later read is the
# truth (a desk "check their news now" against news.yml's sweep; a website
# saved at the desk, which looks for its board, against discovery.yml's weekly
# sweep - discovery_log.json records the attempt, not a ruling). news.json is
# merged by merge_news: the fresher record plus the items the other side added,
# because the model reader's items are ones no later sweep finds again.
FRESHEST = {"news.json": "checked_on", "site_pages_index.json": "fetched_on",
            "discovery_log.json": "on"}


def merge_freshest(base: dict, ours: dict, theirs: dict, stamp: str) -> dict:
    out = dict(theirs)
    for k in dict.fromkeys(list(ours) + list(base)):
        o, t, b = ours.get(k), theirs.get(k), base.get(k)
        if o == t or o == b:
            continue                       # theirs already has it, or ours did not touch it
        if t == b or t is None:
            if o is None:
                out.pop(k, None)
            else:
                out[k] = o
            continue
        if o is None:
            continue
        if str((o or {}).get(stamp) or "") > str((t or {}).get(stamp) or ""):
            out[k] = o
    return out


def merge_news(base: dict, ours: dict, theirs: dict) -> dict:
    """news.json: the fresher record of a company, PLUS every item the other side
    added that the fresher side does not hold.

    "The later read is the truth" held while every item was the parser's: a later
    sweep of the same newsroom found again what an earlier one had. The model
    reader's items (news_reader.py --land) are on newsrooms the parser finds
    nothing dated on, so a sweep can never find them again, and a land meeting a
    same-day sweep (a tie goes to theirs) or a sweep replayed after midnight (the
    later checked_on) erased them without a conflict. Nothing stored is ever
    removed by either writer (news.merge_items), so an item one side added since
    the base and the other side lacks is one it never saw, not one it removed; an
    item in the base that the fresher side dropped stays dropped. A url both hold
    is the fresher side's (today's reading); first_seen stays the item's own; the
    KEEP newest are kept; state and checked_on are the fresher record's."""
    import news
    out = merge_freshest(base, ours, theirs, "checked_on")

    def urls(rec) -> set:
        return {news._norm_url(str(i["url"])) for i in (rec or {}).get("items") or []
                if isinstance(i, dict) and i.get("url")} if isinstance(rec, dict) else set()

    for k in [k for k in ours if k in theirs]:
        o, t, b = ours[k], theirs[k], base.get(k)
        w = out.get(k)
        if o == t or o == b or t == b or not all(isinstance(x, dict) for x in (o, t, w)):
            continue
        other = t if w is o else o
        have = urls(b) | urls(w)
        extra = []
        for i in other.get("items") or []:
            if not (isinstance(i, dict) and i.get("url") and i.get("date")):
                continue
            u = news._norm_url(str(i["url"]))
            if u not in have:
                have.add(u)
                extra.append(i)
        if extra:
            items = sorted(list(w.get("items") or []) + extra,
                           key=lambda x: str(x.get("date") or ""), reverse=True)[:news.KEEP]
            out[k] = {**w, "items": items}
    return out


# THE JOB ADS, one file a company, {"ads": {address: entry}} (jd_store). Not a
# file a build draws and not a crawl record: the nightly, a fill by hand and a
# redraw's owner each file ads, and both sides' readings are kept.
ADS_DIR = "data/jd/"


def merge_ads(base: dict, ours: dict, theirs: dict) -> dict:
    """Two sides' ads of one company, entry by entry. NEVER A CONFLICT.

    Merged review, 2026-12-24: the generic rule read an ad both sides had filed
    as "added differently on both sides", and the resolver left it for a person
    - which, in the nightly's push step, threw away a crawl of 2.5 hours over
    one job description. Nobody has a ruling to lose here: an entry is a
    reading of the employer's page, so the later reading is the truth (`read_on`,
    and on the same day the carried commit's, which was read last). Its posting
    ids are both sides', less any one that either side took off since the base
    (an id moves when a reading at another address claims it). An entry one side
    dropped and the other read again is kept: jd_store.settle, which runs after
    the rebase with the board beside it, drops it if the job is gone."""
    out: dict = {}
    for k in dict.fromkeys(list(theirs) + list(ours)):
        b, o, t = base.get(k), ours.get(k), theirs.get(k)
        if o == t or t == b:
            win = o
        elif o == b:
            win = t
        elif not isinstance(o, dict) or not isinstance(t, dict):
            win = o if isinstance(o, dict) else t
        else:
            win = t if str(t.get("read_on") or "") > str(o.get("read_on") or "") else o
            bi, oi, ti = (set(x.get("ids") or ()) if isinstance(x, dict) else set() for x in (b, o, t))
            ids = {i for i in oi | ti if (i in oi and i in ti) or i not in bi} or oi | ti
            win = {**win, "ids": sorted(ids)}
        if win is not None:
            out[k] = win
    return out


def _merge_ads_text(base: str | None, ours: str | None, theirs: str | None) -> str | None:
    """merge_ads over the files as they are written; None where no ad is left (a
    file one side has dropped is a side with no ads)."""
    import jd_store

    def ads(text):
        doc = _loads(text) if text is not None else {}
        got = doc.get("ads") if isinstance(doc, dict) else None
        if text is not None and not isinstance(got, dict):
            raise Conflict("not a file of job ads")
        return got or {}
    merged = merge_ads(ads(base), ads(ours), ads(theirs))
    return jd_store.body(merged) if merged else None


def is_generated(path: str) -> bool:
    return path in GENERATED or any(path.startswith(d) for d in GENERATED_DIRS)


def dumps_like(obj, like: str | None) -> str:
    """Serialise the way the file on the other side is serialised, so a merge
    rewrites only what it changed: companies.json is committed with indent 2
    (refresh.py), decision files with indent 1 (admin.write_atomic)."""
    indent = 1
    ascii_only = True
    if like:
        m = re.search(r"\n( +)\S", like)
        indent = len(m.group(1)) if m else None
        ascii_only = like.isascii()
    return json.dumps(obj, indent=indent, ensure_ascii=ascii_only) + "\n"


def _loads(text: str | None):
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError as exc:
        raise Conflict(f"not JSON: {exc}") from exc


def merge_text(path: str, base: str | None, ours: str | None,
               theirs: str | None) -> tuple[str | None, list]:
    """Three-way merge of one file's TEXT. Returns (merged text, conflicts);
    merged is None when the file is deleted. `ours` is the side whose edits
    are being carried onto `theirs` (the publisher: the desk; the nightly's
    resolver: the bot's replayed commit)."""
    if ours == theirs:
        return ours, []
    if ours == base:
        return theirs, []
    if theirs == base:
        return ours, []
    name = path.rsplit("/", 1)[-1]
    if path.startswith("data/refusals/") and name.endswith(".json"):
        # THE CRAWLER'S LEDGER OF REFUSALS (2026-12-26, "comply with
        # cloudflare"): settled by host, the newest time kept - never by
        # name (data/refusals/news.json is not news.json) and never stopping
        # a push, so a busy night cannot cost the night's commit.
        import refusals_ledger
        return refusals_ledger.union_text(base, ours, theirs), []
    if is_generated(path):
        return None, [f"{path}: a generated file changed on both sides; it is "
                      f"redrawn, never merged"]
    if path.startswith(ADS_DIR):
        try:
            return _merge_ads_text(base, ours, theirs), []
        except Conflict as exc:
            return theirs, [f"{path}: {exc}"]
    if ours is None or theirs is None:
        return (theirs if ours is None else ours), [
            f"{path}: deleted on one side and changed on the other"]
    try:
        if name.endswith(".jsonl"):
            lines = merge_lines((base or "").splitlines(), ours.splitlines(),
                                theirs.splitlines())
            return "\n".join(lines) + ("\n" if lines else ""), []
        b, o, t = _loads(base), _loads(ours), _loads(theirs)
    except Conflict as exc:
        return theirs, [f"{path}: {exc}"]
    scrub = _scrub_shape(path, name, b, o, t)
    if scrub is not None:
        merged, conflicts = scrub
    elif name == "news.json" and isinstance(o, dict) and isinstance(t, dict):
        merged, conflicts = merge_news(b if isinstance(b, dict) else {}, o, t), []
    elif name in FRESHEST and isinstance(o, dict) and isinstance(t, dict):
        merged, conflicts = merge_freshest(b if isinstance(b, dict) else {}, o, t,
                                           FRESHEST[name]), []
    elif path == "data/companies.json" and isinstance(o, list) and isinstance(t, list):
        merged, conflicts = merge_companies(b if isinstance(b, list) else [], o, t)
    elif name in SHAPED:
        import journal
        B = journal.snapshot(b, name) if b is not None else {}
        merged_map, conflicts = merge_records(B, journal.snapshot(o, name),
                                              journal.snapshot(t, name),
                                              key=name, deletable=())
        merged = journal.as_payload(t, merged_map, name)
    elif isinstance(o, list) and isinstance(t, list) and all(
            isinstance(x, dict) and x.get("id") for x in o + t):
        merged, conflicts = merge_list_by_id(b if isinstance(b, list) else [], o, t, name)
    elif isinstance(o, dict) and isinstance(t, dict):
        merged, conflicts = merge_dict(b if isinstance(b, dict) else {}, o, t, name)
    else:
        return theirs, [f"{path}: changed on both sides and not a shape that "
                        f"merges by record"]
    return dumps_like(merged, theirs), conflicts
