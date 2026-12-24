#!/usr/bin/env python3
"""The job ads themselves: data/jd/<company_id>.json, one file per company.

    python3 scripts/jd_store.py            # what the store holds, and whether it is sound
    python3 scripts/jd_store.py --check    # the same, exit 1 on any problem

THE OWNER'S RULING, 2026-12-24: "Show it, text in the public repo". He asked
for the full description of every job on the site, was shown the choices (a
private database, the built site only, an excerpt and a link) and chose this
one: read every job's ad, show the whole of it on the role's page, commit the
text with the rest of the data. That reverses the 2026-10-08 removal, when 816
ads were taken out of data/jd_cache.json and the rule became "the repo keeps
no job ads". The rule now is WHERE: ad text lives under data/jd/ and nowhere
else (selftest check_job_ad_text_lives_in_data_jd_only).

ONE WRITER. build_board (the text every list-response board hands over each
night), read_descriptions (the boards that publish the ad only on the posting's
own page) and its --fill all go through plan()/put() here, so the five rules
below are applied in one place and cannot drift between three scripts.

  1. NEVER IN board.json. That file is downloaded whole by every visitor
     before the board draws a row; 3,026 ads at about 6,500 characters would
     take it from 8 MB past Cloudflare Pages' 25 MiB limit for one file. A
     posting carries only `jd_chars`, the length of the text on file, so the
     page knows there is an ad to fetch (data/jd/<company_id>.json, when the
     role is opened) and never asks for one that is not there.

  2. KEYED BY THE POSTING'S OWN ADDRESS, not by our posting id. An id is a
     hash of the title, the address and the place, and 52 of 536 "new"
     postings in eight nights were the same job re-keyed by an edited title
     (audit, 2026-12-24). Keyed by id, an edited title would orphan the text
     and ask the employer's server for it again. Each entry lists the ids on
     tonight's board it belongs to (`ids`), which is what the page looks up.

  3. THE NO-ADDRESS RULE STAYS. About one ad in five prints a contact e-mail
     address (179 of the 816 held until 10-08) and one in twenty a phone
     number, and no tracked file may carry a person's address (privacy.py,
     selftest check_no_person_in_the_repo). clean() replaces both with a plain
     marker before anything is stored; problems() refuses a file that holds one.

  4. AN AD LEAVES WHEN ITS JOB DOES. The nightly build drops every entry with
     no posting left on the board. A redraw (quick_rebuild) never writes here:
     it only re-marks the postings, so an entry may outlive its posting until
     the next crawl and no longer. THIS DOES NOT REMOVE IT FROM GIT HISTORY: a
     committed ad stays readable in the public repository's history after the
     job closes (open problem co-jd-ads-stay-in-git-history).

  5. A TEASER IS NOT AN AD. A row its fetcher flagged `_jd_is_teaser` (a
     110-character list preview) and a text under MIN_CHARS are never stored
     and never marked.

WHAT AN ENTRY IS:

    {"text":    the ad, plain text: a blank line between paragraphs, "- " in
                front of a list item, "## " in front of a heading (ats.ad_shape),
     "chars":   len(text),
     "sha":     the first 16 hex of text's sha-256; an entry is rewritten only
                when this changes, so an unchanged board costs git nothing,
     "read_on": the day this text was first read as it stands,
     "source":  "list" (the board's own list answer), "detail" (the posting's
                own page, read_descriptions) or "capture",
     "ids":     the posting ids on the board this ad belongs to,
     "cut_from": the full length, only where the text was cut at MAX_CHARS}
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import privacy                                              # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "jd"

# What a posting on the board carries where its ad is on file: the length.
MARK = "jd_chars"
# THE LONGEST AD KEPT. The 816 held until 2026-10-08 averaged 6,569 characters
# and the longest was 15,404; twice that is an ad, ten times that is a page
# that was not an ad (a whole careers site in one description field). Cut at a
# line end, and said: `cut_from` carries the full length and the page says the
# rest is on the employer's posting.
MAX_CHARS = 30_000
# The shortest. Under this it is a label ("See attached", "Apply within"), not
# a description, and showing it as "the full ad" would be the false statement.
MIN_CHARS = 200
# A reading from the posting's own page is asked again after this many days
# (read_descriptions). A list board's text is refreshed by every night's crawl.
REREAD_DAYS = 30
SOURCES = ("list", "detail", "capture")
NUMBER_REMOVED = "[number removed]"
ENTRY_KEYS = {"text", "chars", "sha", "read_on", "source", "ids", "cut_from"}
# A company id as it may name a file: the id shape companies.json uses, no
# dot-file, no path. Refused otherwise rather than cleaned (a cleaned name
# would be a second company's file).
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029\ufeff]")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def leaks(text: str) -> bool:
    """Does `text` still carry somebody's e-mail address or a phone-shaped number?"""
    return bool(privacy.addresses(text)) or privacy.phone_in(text)


def clean(text) -> tuple[str, int]:
    """(`text` as the store keeps it, its full length if it was cut else 0).

    Addresses and phone-shaped numbers out (rule 3), control characters out,
    trailing spaces off each line, never more than one blank line running, cut
    at MAX_CHARS on a line end. IDEMPOTENT: clean(clean(x)[0])[0] is the same
    text, which is how problems() tells a file this function wrote from one
    somebody edited by hand.

    "[number removed]" and not "[phone removed]": the shape (ten digits however
    written) is also a requisition number's, and the marker must not claim to
    know which it took out.
    """
    if not isinstance(text, str):
        return "", 0
    t = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    t = _CONTROL.sub(" ", t)
    t = privacy.redact(t)
    t = privacy.INTL_PHONE.sub(NUMBER_REMOVED, t)
    t = privacy.PHONE.sub(NUMBER_REMOVED, t)
    t = "\n".join(line.rstrip() for line in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    full = len(t)
    if full <= MAX_CHARS:
        return t, 0
    cut = t.rfind("\n", MAX_CHARS // 2, MAX_CHARS)
    t = t[:cut if cut > 0 else MAX_CHARS].rstrip()
    return t, full


def entry(text, source: str, today: str, ids) -> dict | None:
    """The entry for one ad, or None where there is no ad to keep (rule 5)."""
    kept, full = clean(text)
    if len(kept) < MIN_CHARS:
        return None
    e = {"text": kept, "chars": len(kept), "sha": digest(kept), "read_on": today,
         "source": source if source in SOURCES else "list", "ids": sorted(set(ids))}
    if full:
        e["cut_from"] = full
    return e


def has_text(e) -> bool:
    return isinstance(e, dict) and isinstance(e.get("text"), str) and bool(e["text"])


def body(ads: dict) -> str:
    """One company's file, as written: stable key order, ASCII, a final newline
    (the shape data/detail/ files have, so a diff is only what changed)."""
    return json.dumps({"ads": ads}, indent=1, sort_keys=True) + "\n"


def load(jd_dir: pathlib.Path, cid: str) -> dict:
    """One company's ads, {key: entry}; {} for no file or one that will not read."""
    try:
        doc = json.loads((jd_dir / f"{cid}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    ads = doc.get("ads") if isinstance(doc, dict) else None
    return {k: v for k, v in ads.items() if isinstance(v, dict)} if isinstance(ads, dict) else {}


def load_all(jd_dir: pathlib.Path) -> dict[str, dict]:
    """Every company's ads on disk, {company_id: {key: entry}}."""
    if not jd_dir.is_dir():
        return {}
    return {f.stem: load(jd_dir, f.stem) for f in sorted(jd_dir.glob("*.json"))}


def mark(postings: list, docs: dict[str, dict]) -> int:
    """Set `jd_chars` on every posting whose ad is in `docs`, take it off every
    other one, and say how many carry it. The crawl and a redraw both end here,
    so the mark on the board is always a statement about the files beside it."""
    chars: dict[tuple, int] = {}
    for cid, ads in docs.items():
        for key in sorted(ads):
            e = ads[key]
            if has_text(e):
                for pid in e.get("ids") or ():
                    chars.setdefault((cid, pid), e.get("chars") or len(e["text"]))
    n = 0
    for p in postings:
        if not isinstance(p, dict):
            continue
        c = chars.get((p.get("company_id"), p.get("id")))
        if c:
            p[MARK] = c
            n += 1
        else:
            p.pop(MARK, None)
    return n


def key_of(row: dict, url: str) -> str:
    """The store key of a fetched row: the address its own ad is read at where
    the fetcher kept one (`_jd_key`), else the posting's public address."""
    k = row.get("_jd_key")
    return k if isinstance(k, str) and k else (url or "")


def plan(jd_dir: pathlib.Path, postings: list, fresh: list, today: str) -> dict:
    """What tonight's crawl leaves in the store. Writes nothing; marks `postings`.

    `fresh` is one row per posting the crawl drew from a board tonight:
    {"company_id", "key", "id", "text", "source"}, text "" where the board gave
    none (a detail board, a teaser). Per company:

      - a row with text is an entry, rewritten only if its sha changed;
      - a row without keeps the entry already at its key (read_descriptions
        read it from the posting's own page), now listing tonight's ids;
      - an entry no row named is kept only while a posting on the board still
        carries its address or one of its ids (a board that did not answer
        tonight, whose rows were carried);
      - everything else is dropped: the job is off the board (rule 4).

    Returns {"bodies": {company_id: file text}, "docs", "counts"}.
    """
    on: dict[str, dict] = collections.defaultdict(dict)       # cid -> {posting id: url}
    for p in postings:
        if isinstance(p, dict) and p.get("id"):
            on[p.get("company_id")][p["id"]] = p.get("url") or ""
    rows: dict[str, dict] = collections.defaultdict(dict)     # cid -> key -> {"ids", "text", "source"}
    live = [r for r in fresh or () if r.get("company_id") and r.get("key") and r.get("id")
            and r["id"] in on.get(r["company_id"], {})]      # (not held, filtered or dropped)
    # TWO ADS AT ONE ADDRESS ARE NEVER ONE ENTRY. A careers page that carries
    # several JobPosting blocks hands every row the PAGE's address, and so does
    # any board whose rows share the list's (346 unread postings shared one on
    # 2026-12-24). Filed under the address alone, the last ad read would stand
    # for all of them: one job's description under another's title. Where the
    # texts at one address differ, each row is filed under the address and its
    # own posting id; where they are the same words (one opening advertised in
    # three places at one address) they stay one entry.
    texts: dict[tuple, set] = collections.defaultdict(set)
    for r in live:
        if isinstance(r.get("text"), str) and r["text"].strip():
            texts[(r["company_id"], r["key"])].add(digest(clean(r["text"])[0]))
    for r in live:
        cid, key, pid = r["company_id"], r["key"], r["id"]
        if len(texts.get((cid, key), ())) > 1:
            key = f"{key}#{pid}"
        slot = rows[cid].setdefault(key, {"ids": set(), "text": "", "source": r.get("source") or "list"})
        slot["ids"].add(pid)
        if isinstance(r.get("text"), str) and r["text"].strip():
            slot["text"] = r["text"]
    old = load_all(jd_dir)
    docs: dict[str, dict] = {}
    counts: collections.Counter = collections.Counter()
    for cid in sorted(set(old) | set(rows)):
        if not _ID.match(cid or ""):
            counts["refused_id"] += 1
            continue
        was_all, new, claimed = old.get(cid, {}), {}, set()
        for key in sorted(rows.get(cid, {})):
            slot = rows[cid][key]
            ids = sorted(slot["ids"] - claimed)
            was = was_all.get(key)
            e = entry(slot["text"], slot["source"], today, ids) if slot["text"] and ids else None
            if e is not None:
                if has_text(was) and was.get("sha") == e["sha"]:
                    e = dict(was, ids=ids)                    # the same ad: its first reading stands
                    counts["same"] += 1
                else:
                    counts["changed" if has_text(was) else "new"] += 1
            elif has_text(was) and ids:
                e = dict(was, ids=ids)
                counts["kept"] += 1
            if e is not None:
                new[key] = e
                claimed.update(ids)
        by_url: dict[str, set] = collections.defaultdict(set)
        for pid, url in on.get(cid, {}).items():
            by_url[url].add(pid)
        for key in sorted(was_all):
            if key in new or key in rows.get(cid, {}):
                continue
            was = was_all[key]
            ids = sorted(((set(was.get("ids") or ()) & set(on.get(cid, {}))) | by_url.get(key, set())) - claimed)
            if has_text(was) and ids:
                new[key] = dict(was, ids=ids)
                claimed.update(ids)
                counts["kept"] += 1
        counts["dropped"] += sum(1 for k in was_all if k not in new)
        if new:
            docs[cid] = new
    counts["marked"] = mark(postings, docs)
    return {"bodies": {cid: body(ads) for cid, ads in docs.items()}, "docs": docs, "counts": dict(counts)}


def write(bodies: dict[str, str], jd_dir: pathlib.Path) -> tuple[int, int]:
    """Write each company file that changed and remove each one that is gone
    (build_board.write_details' rule). (written, removed)."""
    jd_dir.mkdir(parents=True, exist_ok=True)
    wrote = gone = 0
    for cid, text in bodies.items():
        f = jd_dir / f"{cid}.json"
        if not f.exists() or f.read_text() != text:
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(text)
            tmp.replace(f)
            wrote += 1
    for f in jd_dir.glob("*.json"):
        if f.stem not in bodies:
            f.unlink()
            gone += 1
    return wrote, gone


def put(jd_dir: pathlib.Path, cid: str, key: str, text, source: str, today: str, ids) -> dict | None:
    """File ONE ad read outside the crawl (read_descriptions, its --fill) and
    return the entry kept, or None where there was no ad to keep. The same
    rules as plan(): cleaned, floored, rewritten only when the sha changed -
    except that a detail reading's `read_on` moves to today either way, because
    that date is what the 30-day re-read counts from."""
    if not _ID.match(cid or "") or not key:
        return None
    ids = sorted(set(ids or ()))
    e = entry(text, source, today, ids)
    if e is None or not ids:
        return None
    ads = load(jd_dir, cid)
    was = ads.get(key)
    if has_text(was) and was.get("sha") == e["sha"] and source != "detail":
        e = dict(was, ids=ids)
    # a posting belongs to one entry: this reading takes its ids from any other
    for k in [k for k in ads if k != key]:
        left = [i for i in ads[k].get("ids") or () if i not in ids]
        if left:
            ads[k] = dict(ads[k], ids=left)
        else:
            del ads[k]
    ads[key] = e
    jd_dir.mkdir(parents=True, exist_ok=True)
    f = jd_dir / f"{cid}.json"
    text_out = body(ads)
    if not f.exists() or f.read_text() != text_out:
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(text_out)
        tmp.replace(f)
    return e


def problems(jd_dir: pathlib.Path, board: dict, today: str | None = None) -> list[str]:
    """Everything wrong with the store as it stands beside `board`. Empty is sound.

    Never quotes an ad or an address: each line names the file, the entry's
    place in it and the rule, because these lines go to a public Actions log.

    Held always: only <company_id>.json files; each entry whole, cleaned
    (clean() leaves it as it is), free of addresses and numbers, its length and
    digest its own; no posting in two entries; and THE MARK IS THE FILE'S: a
    posting carries `jd_chars` exactly when an entry lists it, with that length.
    Held on a board straight from a crawl, and waived on one redrawn since (a
    redraw never writes the store): every id an entry lists is on the board.
    """
    out: list[str] = []
    today = today or dt.date.today().isoformat()
    postings = [p for p in (board.get("postings") or []) if isinstance(p, dict)]
    on = {(p.get("company_id"), p.get("id")) for p in postings}
    redrawn = isinstance(board.get("redrawn"), dict)
    listed: dict[tuple, int] = {}
    if jd_dir.is_dir():
        for f in sorted(jd_dir.iterdir()):
            rel = f"data/jd/{f.name}"
            if f.is_dir() or f.suffix != ".json" or not _ID.match(f.stem):
                out.append(f"{rel}: only <company_id>.json files live here")
                continue
            try:
                doc = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                out.append(f"{rel}: does not read as JSON")
                continue
            ads = doc.get("ads") if isinstance(doc, dict) else None
            if not isinstance(ads, dict) or not ads or set(doc) != {"ads"}:
                out.append(f"{rel}: is not {{\"ads\": {{address: entry}}}} with at least one entry")
                continue
            if f.read_text() != body(ads):
                out.append(f"{rel}: is not written as jd_store writes it (hand-edited?)")
            for n, key in enumerate(sorted(ads), 1):
                e, where = ads[key], f"{rel} entry {n}"
                if not isinstance(e, dict) or not has_text(e) or set(e) - ENTRY_KEYS:
                    out.append(f"{where}: is not an entry with text and the known keys")
                    continue
                text = e["text"]
                if clean(text) != (text, 0) or leaks(text):
                    out.append(f"{where}: its text is not as clean() leaves it (an address, a number, "
                               f"or over {MAX_CHARS:,} characters)")
                if not MIN_CHARS <= len(text) or e.get("chars") != len(text) or e.get("sha") != digest(text):
                    out.append(f"{where}: its length or digest is not its text's")
                day = e.get("read_on")
                if not (isinstance(day, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", day) and day <= today) \
                        or e.get("source") not in SOURCES:
                    out.append(f"{where}: read_on is not a day up to today, or its source is unknown")
                ids = e.get("ids")
                if not (isinstance(ids, list) and ids and ids == sorted(set(ids))
                        and all(isinstance(i, str) for i in ids)):
                    out.append(f"{where}: lists no posting ids (sorted, each once)")
                    continue
                for pid in ids:
                    if (f.stem, pid) in listed:
                        out.append(f"{where}: a posting it lists is in another entry too")
                    listed[(f.stem, pid)] = e["chars"]
                gone = [i for i in ids if (f.stem, i) not in on]
                if gone and not redrawn:
                    out.append(f"{where}: {len(gone)} of its {len(ids)} posting(s) are not on the board; "
                               f"an ad leaves the night its job does")
    unmarked = wrong = 0
    for p in postings:
        want = listed.get((p.get("company_id"), p.get("id")))
        if p.get(MARK) != want:
            if want is None:
                wrong += 1
            else:
                unmarked += 1
    if wrong:
        out.append(f"data/board.json: {wrong} posting(s) carry {MARK} with no ad of that length on file; "
                   f"the page would promise text it cannot fetch")
    if unmarked:
        out.append(f"data/board.json: {unmarked} posting(s) have an ad on file and no {MARK} (or another length); "
                   f"run a redraw (quick_rebuild.py --write) after anything but the crawl fills the store")
    return out


def main() -> int:
    check = "--check" in sys.argv[1:]
    try:
        board = json.loads((ROOT / "data" / "board.json").read_text())
    except (OSError, json.JSONDecodeError):
        print("no data/board.json to read the store against", file=sys.stderr)
        return 1
    docs = load_all(DIR)
    ads = [e for d in docs.values() for e in d.values() if has_text(e)]
    postings = board.get("postings") or []
    marked = sum(1 for p in postings if p.get(MARK))
    print(f"data/jd: {len(ads):,} ad(s) at {len(docs):,} company(ies), "
          f"{sum(e['chars'] for e in ads):,} characters; "
          f"{marked:,} of {len(postings):,} postings on the board carry {MARK}")
    by_source = collections.Counter(e.get("source") for e in ads)
    if by_source:
        print("  by source: " + ", ".join(f"{n:,} {s}" for s, n in sorted(by_source.items())))
    bad = problems(DIR, board)
    for line in bad[:40]:
        print("  PROBLEM " + line)
    if len(bad) > 40:
        print(f"  ... and {len(bad) - 40} more")
    return 1 if (bad and check) else 0


if __name__ == "__main__":
    sys.exit(main())
