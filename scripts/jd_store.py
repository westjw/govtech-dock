#!/usr/bin/env python3
"""The job ads themselves: data/jd/<company_id>.json, one file per company.

    python3 scripts/jd_store.py            # what the store holds, and whether it is sound
    python3 scripts/jd_store.py --check    # the same, exit 1 on any problem
    python3 scripts/jd_store.py --reclean  # the ads on file under today's rules for contact
                                           # details (dry; --write writes; then a redraw)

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
     marker before anything is stored (ad_contacts says what counts, in the
     thirteen languages the ads come in); problems() refuses a file that holds one.
     AND AN AD clean() COULD NOT CLEAN IS NOT STORED (entry, refusal): the
     review of 2026-12-24 hid an address behind a zero-width space and behind
     an accented letter, and each was filed. One ad not shown is the smaller
     loss than a night that stops on the repository's own check.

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
import html
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ad_contacts                                          # noqa: E402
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
ONE_BLOCK = 1_500
# A reading from the posting's own page is asked again after this many days
# (read_descriptions). A list board's text is refreshed by every night's crawl.
REREAD_DAYS = 30
SOURCES = ("list", "detail", "capture")
NUMBER_REMOVED = ad_contacts.NUMBER_REMOVED
ENTRY_KEYS = {"text", "chars", "sha", "read_on", "source", "ids", "cut_from"}
# A company id as it may name a file: the id shape companies.json uses, no
# dot-file, no path. Refused otherwise rather than cleaned (a cleaned name
# would be a second company's file).
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")
# CHARACTERS NOBODY SEES, taken out (not spaced) before anything is looked for.
# The review of 2026-12-24 put a zero-width space between an address's name
# and its @: the address pattern saw no address, the ad was filed, and the
# file - then written ASCII-escaped, so the character is the six letters \u200b -
# read as an address to check_no_person_in_the_repo, which would have failed
# the nightly's closing self-test and stopped the next night before its crawl.
# 3 of 29 real ads sampled that day carried a zero-width character. And A LONE
# SURROGATE, which Python's json.loads accepts from a board's answer and
# utf-8 refuses to encode: one such ad raised in digest() and ended the whole
# build after the crawl, every night it stayed posted.
_UNSEEN = re.compile("[\u00ad\u034f\u061c\u180b-\u180f\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u206f"
                     "\ufeff\ufff9-\ufffb\ud800-\udfff]"
                     # a joiner or a variation selector is part of the picture
                     # after a symbol (a three-part emoji) and nothing a reader
                     # sees anywhere else
                     "|(?<![\u203c-\u3299\U0001f000-\U0001faff])[\u200d\ufe00-\ufe0f]")
# a hyphen typed as U+2010 or U+2011 is a hyphen to a reader and to a phone number
_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-"})
_SPACES = re.compile(r"[^\S\n]+")
_HALF = re.compile("[\ud800-\udfff]")
# every entity but the angle brackets, whose escape is left as the words it is
_ESCAPED = re.compile(r"&(?!(?:lt|gt|#0*6[02]|#x0*3[ce]);)(?:#\d{1,7}|#x[0-9a-f]{1,6}|[a-z][a-z0-9]{1,30});", re.I)
_HIDDEN_ADDRESS = re.compile(r"\[email\s*protected\]", re.I)

def digest(text: str) -> str:
    # (surrogatepass: a digest is asked of text clean() has not seen too, and
    # must never be what raises)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def leaks(text: str) -> bool:
    """Does `text` still carry somebody's e-mail address or a telephone number -
    AS IT IS, OR AS ITS FILE SPELLS IT? The repository's own check (selftest
    check_no_person_in_the_repo) reads the file, not the text, so body() writes
    the characters themselves (UTF-8). Written as ASCII escapes, the curly quote
    of a fraud notice ("mail comes from an address ending in @company.com", the
    domain in curly quotes) stood in the file as letters and digits before the
    @, and the whole ad was refused (Grant Street Group's two, 2026-12-24).
    And ad_contacts.carries is a second look as well as the scrub's own: a shape
    the scrub has no rule for, beside a word for a telephone, is refused."""
    return bool(privacy.addresses(text)) or bool(privacy.addresses(json.dumps(text, ensure_ascii=False))) \
        or ad_contacts.carries(text)


def _unescaped(m: re.Match) -> str:
    got = html.unescape(m.group(0))
    return m.group(0) if got.endswith(";") or len(got) >= len(m.group(0)) else got


def _scrub(t: str) -> str:
    """One pass of clean(): what nobody sees out, whitespace settled, THEN the
    addresses and numbers (ad_contacts). In that order because a number is found
    by its separators: "(555) 123" at a line's end with a stray space after it
    and "4567" on the next line was no number until the space was stripped,
    which used to happen after the look - so the store filed what its own check
    then refused (review, 2026-12-24)."""
    # A page's own markup left in its words, seen in 4 of 1,754 ads read by eye
    # (2026-12-24): an ampersand escaped twice, and the words a site prints where
    # it hides an address from robots, which mean what our own mask says.
    # Undone until nothing is left to undo: a page escapes again on every save, and
    # a text half undone is not as clean() leaves it (blind review, 2026-12-24). Each
    # turn shortens the text, so it ends.
    was = None
    while was != t:
        was, t = t, _ESCAPED.sub(_unescaped, t)
    t = _HIDDEN_ADDRESS.sub("[address removed]", t)
    t = _UNSEEN.sub("", t).translate(_HYPHENS)
    t = _CONTROL.sub(" ", t)
    t = "\n".join(_SPACES.sub(" ", line).strip() for line in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    # a company's domain on a line of its own joins the line before it: JSON writes
    # the line's end as a backslash and an n, and that n before the @ reads as an address
    t = re.sub(r"\n+(?=@)", " ", t)
    return ad_contacts.scrub_numbers(ad_contacts.scrub_addresses(t))


def clean(text) -> tuple[str, int]:
    """(`text` as the store keeps it, its full length if it was cut else 0).

    Characters nobody sees out, each line's spaces settled, never more than
    one blank line running, THEN addresses and phone-shaped numbers out (rule
    3; _scrub says why in that order), cut at MAX_CHARS on a line end.
    IDEMPOTENT: clean(clean(x)[0])[0] is the same text, which is how problems()
    tells a file this function wrote from one somebody edited by hand.

    "[number removed]" and not "[phone removed]": the shape (ten digits however
    written) is also a requisition number's where nothing beside it says so, and
    the marker must not claim to know which it took out.
    """
    if not isinstance(text, str):
        return "", 0
    t = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    # to a fixed point: taking a number out can settle the line it stood on
    for _ in range(4):
        was, t = t, _scrub(t)
        if t == was:
            break
    full = len(t)
    if full <= MAX_CHARS:
        return t, 0
    cut = t.rfind("\n", MAX_CHARS // 2, MAX_CHARS)
    t = t[:cut if cut > 0 else MAX_CHARS].rstrip()
    return t, full


def refusal(text) -> str:
    """Why `text` is no entry: "" (it is one), "short" (rule 5: a label or a
    teaser) or "leak" - clean() ran and an address or a number is still there.
    THAT ONE IS NOT STORED AT ALL: a file holding it fails the repository's
    check on the next push and stops the night after. One ad not shown is the
    smaller loss, and it is counted where a person reads it (the build's line,
    the reader's outcome table)."""
    kept, _full = clean(text)
    if len(kept) < MIN_CHARS:
        return "short"
    return "leak" if leaks(kept) else ""


def entry(text, source: str, today: str, ids) -> dict | None:
    """The entry for one ad, or None where there is no ad to keep (rule 5) or
    none that may be kept (refusal)."""
    kept, full = clean(text)
    if len(kept) < MIN_CHARS or leaks(kept):
        return None
    e = {"text": kept, "chars": len(kept), "sha": digest(kept), "read_on": today,
         "source": source if source in SOURCES else "list", "ids": sorted(set(ids))}
    if full:
        e["cut_from"] = full
    return e


def one_block(text) -> bool:
    """An ad with its shape lost: over ONE_BLOCK characters and not one line
    break. No employer writes that; a list answer flattened it on the way."""
    return isinstance(text, str) and len(text) > ONE_BLOCK and "\n" not in text.strip()


def has_text(e) -> bool:
    return isinstance(e, dict) and isinstance(e.get("text"), str) and bool(e["text"])


def recleaned(e: dict) -> dict | None:
    """An entry on file as today's clean() would have written it, or None where
    it may no longer be kept. A rule that got stricter since an ad was filed
    must reach that ad too: its posting's page is read once a month, and until
    then the file would fail the store's own check (problems) every night."""
    if not has_text(e):
        return e
    kept, _full = clean(e["text"])
    if kept == e["text"]:
        return e if not leaks(kept) else None
    if refusal(kept):
        return None
    return dict(e, text=kept, chars=len(kept), sha=digest(kept))


def reclean(jd_dir: pathlib.Path) -> tuple[dict[str, str], int, int]:
    """(every file as today's rules write it, entries changed, entries refused).
    Writes nothing; main()'s --reclean --write does, through write()."""
    bodies, changed, refused = {}, 0, 0
    for cid, ads in load_all(jd_dir).items():
        new = {k: recleaned(e) for k, e in ads.items()}
        refused += sum(1 for e in new.values() if e is None)
        changed += sum(1 for k, e in new.items() if e is not None and e != ads[k])
        new = {k: e for k, e in new.items() if e is not None}
        if new:
            bodies[cid] = body(new)
    return bodies, changed, refused


def body(ads: dict) -> str:
    """One company's file, as written: stable key order, UTF-8, a final newline
    (the shape data/detail/ files have, so a diff is only what changed)."""
    out = json.dumps({"ads": ads}, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    # (half an emoji in a posting's title is in its id: utf-8 will not encode it, and
    # the write comes after the whole crawl. It is written as the escape it came as.)
    return _HALF.sub(lambda m: "\\u%04x" % ord(m.group(0)), out)


def load(jd_dir: pathlib.Path, cid: str) -> dict:
    """One company's ads, {key: entry}; {} for no file or one that will not read."""
    try:
        doc = json.loads((jd_dir / f"{cid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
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
    url = {(p.get("company_id"), p.get("id")): p.get("url") or "" for p in postings if isinstance(p, dict)}
    chars: dict[tuple, int] = {}
    for cid, ads in docs.items():
        for key in sorted(ads):
            e = ads[key]
            if has_text(e):
                for pid in e.get("ids") or ():
                    if not _another_job(key, url.get((cid, pid))):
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


def at(url) -> str:
    """An address as two addresses are compared: no scheme, no "www.", no
    slash at the end. A company's careers page is www.x.test/careers on file
    and x.test/careers/ on its postings (3 companies on 2026-12-24). A query
    or a fragment stays: it may be what makes the address one posting's own."""
    return re.sub(r"\A(?:https?://)?(?:www\.)?", "", str(url or "").strip(), flags=re.I).rstrip("/")


# ats._PAYLOCITY_JOB again, not imported: this file runs with the standard library
# alone after a rebase (settle), where ats's own imports may not be there
_PAYLOCITY_JOB = re.compile(r"https://recruiting\.paylocity\.com/recruiting/jobs/details/(\d+)/?(?:[?#].*)?", re.I)


def _another_job(key: str, url) -> bool:
    """Do an ad's key and a posting's address each name a Paylocity job, and not
    the same one?"""
    a, b = (_PAYLOCITY_JOB.fullmatch(x.strip()) if isinstance(x, str) else None for x in (key, url))
    return bool(a and b and a.group(1) != b.group(1))


def hand_over(old: dict[str, dict], postings: list, keys=()) -> tuple[dict[str, dict], int]:
    """`old` with the ads of a company that LEFT THE BOARD under the company its
    postings are now under, and how many moved. `old` itself is not changed.

    A board that changes hands (its holder merged away; the company that followed
    it reads the same board) brings every posting back under the heir's id at the
    same address. The store is one file a company, so those ads were dropped as
    jobs gone and each page asked for again (merged review, 2026-12-24).

    Only where nothing is guessed: the old company has no posting on the board
    at all, exactly ONE company carries the ad's address now, and that company
    has no ad of its own there. An id moves by its rest (the title, address and
    place after the company); an ad filed for one posting of a shared address
    (`address#id`) moves only with that posting. `keys` are (company, address)
    pairs beyond the postings' own (a fetcher's `_jd_key`)."""
    on: dict[str, set] = collections.defaultdict(set)
    at: dict[str, set] = collections.defaultdict(set)         # address -> companies carrying it
    for p in postings:
        if isinstance(p, dict) and p.get("company_id") and p.get("id"):
            on[p["company_id"]].add(p["id"])
            at[p.get("url") or ""].add(p["company_id"])
    for cid, addr in keys:
        at[addr].add(cid)
    out, n = {cid: dict(ads) for cid, ads in old.items()}, 0
    for cid in sorted(set(old) - set(on)):
        for key in sorted(old[cid]):
            e = old[cid][key]
            if not has_text(e):
                continue
            ids = [i for i in e.get("ids") or () if isinstance(i, str)]
            own = next((i for i in ids if key.endswith("#" + i)), None)
            addr = key[:-len(own) - 1] if own else key
            heirs = at.get(addr) if addr else None
            if not heirs or len(heirs) != 1:
                continue
            heir = next(iter(heirs))
            moved = [heir + i[len(cid):] for i in ids if i.startswith(cid + "::")]
            here = sorted(set(moved) & on[heir])
            to = f"{addr}#{here[0]}" if own and here else addr
            if (own and not here) or has_text(out.get(heir, {}).get(to)):
                continue
            out.setdefault(heir, {})[to] = dict(e, ids=here or sorted(moved))
            del out[cid][key]
            n += 1
    return out, n


def pass_on(jd_dir: pathlib.Path, postings: list) -> int:
    """hand_over() on the files themselves; how many ads moved. Read_descriptions
    asks this before it decides what to read: when a redraw has already put a
    board's rows under the company that took it over, the crawl that would move
    the ads runs after the reader, which would have asked for each one again."""
    old = load_all(jd_dir)
    new, n = hand_over(old, postings)
    for cid in new if n else ():
        if new[cid] != old.get(cid):
            f = jd_dir / f"{cid}.json"
            if not new[cid]:
                f.unlink(missing_ok=True)
            elif _ID.match(cid):
                tmp = f.with_suffix(".json.tmp")
                tmp.write_text(body(new[cid]), encoding="utf-8")
                tmp.replace(f)
    return n


def plan(jd_dir: pathlib.Path, postings: list, fresh: list, today: str, boards: dict | None = None) -> dict:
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
      - an entry of a company that left the board goes to the one that took its
        postings over (hand_over);
      - everything else is dropped: the job is off the board (rule 4).

    `boards` is {company_id: the addresses that are its BOARD or its careers
    page, as at() writes them} (build_board.own_board_addresses). What stands there
    is whatever is open tonight, so an ad filed there is one posting's for good.

    Returns {"bodies": {company_id: file text}, "docs", "counts"}.
    """
    counts: collections.Counter = collections.Counter()
    on: dict[str, dict] = collections.defaultdict(dict)       # cid -> {posting id: url}
    title: dict[tuple, object] = {}                           # (cid, posting id) -> its title
    by_url: dict[tuple, set] = collections.defaultdict(set)   # (cid, url) -> posting ids
    for p in postings:
        if isinstance(p, dict) and p.get("id"):
            on[p.get("company_id")][p["id"]] = p.get("url") or ""
            title[(p.get("company_id"), p["id"])] = p.get("title")
            by_url[(p.get("company_id"), p.get("url") or "")].add(p["id"])
    rows: dict[str, dict] = collections.defaultdict(dict)     # cid -> key -> slot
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
    #
    # AND ONE AD IS NEVER TWO TITLES' (review, 2026-12-24). That split fired
    # only when two DIFFERENT texts arrived. An address carrying "Account
    # Executive" with its ad and "Payroll Clerk" with none was one entry
    # listing both, and so was an ad read from a posting's own page the night
    # a second title appeared at its address: one job's description under
    # another's title, which is worse than having none. 52 addresses on the
    # board of that day carried more than one title (313 postings), none yet
    # in a mixed state. So: an address with more than one title on tonight's
    # board (`many`) is keyed per posting, always; a row's text is filed under
    # the ids whose OWN row carried it and no other; and an entry already on
    # file reaches a posting it was not read for only where the address
    # carries one title (the same job re-keyed by an edit, or in another place).
    #
    # AND ONE TITLE ON A BOARD'S OWN ADDRESS IS NOT "THE SAME JOB RE-KEYED"
    # (blind review, 2026-12-24). A Rippling board or a careers page that lists
    # one job today lists another next week at the same address: the Chief of
    # Staff's ad and pay stood under the Payroll Clerk, and the reader, seeing
    # an ad on file, asked nothing for 30 days. Such an address is always
    # keyed per posting (`boards`), however many titles it carries tonight.
    ids_at: dict[tuple, set] = collections.defaultdict(set)
    for r in live:
        ids_at[(r["company_id"], r["key"])].add(r["id"])
    many = {ck for ck in set(ids_at) | set(by_url)
            if len({title.get((ck[0], i)) for i in ids_at.get(ck, set()) | by_url.get(ck, set())}) > 1
            or at(ck[1]) in (boards or {}).get(ck[0], ())}
    texts: dict[tuple, set] = collections.defaultdict(set)
    said: dict[int, str] = {}                                 # row -> its text, where it is one
    for n, r in enumerate(live):
        if isinstance(r.get("text"), str) and r["text"].strip():
            # ONE BAD ROW COSTS ONLY ITSELF. This runs after the whole crawl;
            # a text that raised here (a lone surrogate did, 2026-12-24) ended
            # the build with nothing committed, every night the ad stayed up.
            try:
                texts[(r["company_id"], r["key"])].add(digest(clean(r["text"])[0]))
                said[n] = r["text"]
            except Exception:                                 # noqa: BLE001 - counted, never fatal
                counts["unfiled"] += 1
    for n, r in enumerate(live):
        cid, addr, pid = r["company_id"], r["key"], r["id"]
        key = f"{addr}#{pid}" if (cid, addr) in many or len(texts.get((cid, addr), ())) > 1 else addr
        slot = rows[cid].setdefault(key, {"ids": set(), "bare": set(), "text": "", "addr": addr,
                                          "source": r.get("source") or "list"})
        if n in said:
            slot["ids"].add(pid)
            slot["text"] = said[n]
        else:
            slot["bare"].add(pid)                             # on the board at this address, with no text tonight
    old: dict[str, dict] = {}
    for cid, ads in load_all(jd_dir).items():
        old[cid] = {}
        for key, e in ads.items():
            now = recleaned(e)
            if now is None:
                counts["refused_leak"] += 1
            else:
                old[cid][key] = now
    old, counts["handed_over"] = hand_over(old, postings, {(r["company_id"], r["key"]) for r in live})
    docs: dict[str, dict] = {}
    for cid in sorted(set(old) | set(rows)):
        if not _ID.match(cid or ""):
            counts["refused_id"] += 1
            continue
        was_all, new, claimed = old.get(cid, {}), {}, set()
        for key in sorted(rows.get(cid, {})):
            slot = rows[cid][key]
            ids = sorted(slot["ids"] - claimed)
            was = was_all.get(key)
            e = None
            if slot["text"] and ids and has_text(was) and was.get("source") == "detail" \
                    and one_block(slot["text"]) and not one_block(was["text"]):
                # the list's copy of this ad has no line break in it (Zoho) and
                # its own page's has: the reader asks that page again (REREAD_DAYS)
                slot["text"] = ""
            if slot["text"] and ids:
                try:
                    e = entry(slot["text"], slot["source"], today, ids)
                    if e is None and refusal(slot["text"]) == "leak":
                        counts["refused_leak"] += 1
                except Exception:                             # noqa: BLE001 - counted, never fatal
                    counts["unfiled"] += 1
            if e is not None:
                if has_text(was) and was.get("sha") == e["sha"]:
                    e = dict(was, ids=ids)                    # the same ad: its first reading stands
                    counts["same"] += 1
                else:
                    counts["changed" if has_text(was) else "new"] += 1
            elif has_text(was):
                # no text tonight (a board whose ad is on the posting's own
                # page): the reading on file stands, for tonight's postings at
                # this key (at an address of several titles, or the board's
                # own, the key is one posting's, so it reaches no other)
                ids = sorted((slot["ids"] | slot["bare"]) - claimed)
                if ids:
                    e = dict(was, ids=ids)
                    counts["kept"] += 1
            if e is not None:
                new[key] = e
                claimed.update(ids)
        for key in sorted(was_all):
            if key in new or key in rows.get(cid, {}):
                continue
            was = was_all[key]
            ids = set(was.get("ids") or ()) & set(on.get(cid, {}))
            # A JOB PUT UP AGAIN IS ANOTHER JOB'S AD. A Paylocity role keeps its
            # id when the company closes it and posts the title anew in the same
            # place (ats.fetch_paylocity), under another job number: the old
            # number's ad would stand under it for good, because the reader asks
            # nothing for a posting that carries an ad.
            ids = {i for i in ids if not _another_job(key, on[cid][i])}
            if (cid, key) not in many:
                ids |= by_url.get((cid, key), set())
            ids = sorted(ids - claimed)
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
        if not f.exists() or f.read_text(encoding="utf-8") != text:
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(text, encoding="utf-8")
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
    if not f.exists() or f.read_text(encoding="utf-8") != text_out:
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(text_out, encoding="utf-8")
        tmp.replace(f)
    return e


def problems(jd_dir: pathlib.Path, board: dict, today: str | None = None) -> list[str]:
    """Everything wrong with the store as it stands beside `board`. Empty is sound.

    Never quotes an ad or an address: each line names the file, the entry's
    place in it and the rule, because these lines go to a public Actions log.

    Held always: only <company_id>.json files; each entry whole, cleaned
    (clean() leaves it as it is), free of addresses and numbers as the text
    and as the file spells it, its length and digest its own; no posting in two
    entries and no entry under two titles; no entry of one Paylocity job under
    a posting that links to another (a job put up again keeps its id, not its
    ad: _another_job); and THE MARK IS THE FILE'S: a
    posting carries `jd_chars` exactly when an entry lists it, with that length.
    Held on a board straight from a crawl, and waived on one redrawn since (a
    redraw never writes the store): every id an entry lists is on the board.
    """
    out: list[str] = []
    today = today or dt.date.today().isoformat()
    postings = [p for p in (board.get("postings") or []) if isinstance(p, dict)]
    on = {(p.get("company_id"), p.get("id")) for p in postings}
    title = {(p.get("company_id"), p.get("id")): p.get("title") for p in postings}
    url = {(p.get("company_id"), p.get("id")): p.get("url") or "" for p in postings}
    redrawn = isinstance(board.get("redrawn"), dict)
    listed: dict[tuple, int] = {}
    if jd_dir.is_dir():
        for f in sorted(jd_dir.iterdir()):
            rel = f"data/jd/{f.name}"
            if f.is_dir() or f.suffix != ".json" or not _ID.match(f.stem):
                out.append(f"{rel}: only <company_id>.json files live here")
                continue
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out.append(f"{rel}: does not read as JSON")
                continue
            ads = doc.get("ads") if isinstance(doc, dict) else None
            if not isinstance(ads, dict) or not ads or set(doc) != {"ads"}:
                out.append(f"{rel}: is not {{\"ads\": {{address: entry}}}} with at least one entry")
                continue
            if f.read_text(encoding="utf-8") != body(ads):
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
                if len({title[(f.stem, i)] for i in ids if (f.stem, i) in on}) > 1:
                    out.append(f"{where}: the postings it lists carry different titles; one ad is one "
                               f"job's, never two titles'")
                if any(_another_job(key, url.get((f.stem, i))) for i in ids):
                    out.append(f"{where}: a posting it lists links to another job; the ad is the old one's")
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


def _sound_entry(e: dict, today: str) -> dict | None:
    """`e` as today's rules keep it: itself where it already is, cleaned again
    where clean() has learned something since it was written (a rebase can put
    ads a run wrote with this morning's code beside this evening's rules), None
    where nothing may be kept of it: no text, a source nothing here writes, a
    reading with no day (the reader asks for that ad again).

    A DAY AHEAD OF OURS IS TODAY (blind review, 2026-12-24). A machine on UTC
    dates an ad tomorrow from 19:00 in New York; pushed while a crawl ran, that
    one entry stopped the night's push. The reading is real and only its clock
    is ahead, so the ad stays, dated today."""
    if not has_text(e) or e.get("source") not in SOURCES:
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", e.get("read_on") or ""):
            return None
        if e["read_on"] > today:
            e = dict(e, read_on=today)
        text = e["text"]
        if clean(text) == (text, 0) and not leaks(text) and len(text) >= MIN_CHARS and not set(e) - ENTRY_KEYS \
                and e.get("chars") == len(text) and e.get("sha") == digest(text):
            return e
        again = entry(text, e["source"], e["read_on"], e.get("ids") or ())
        if again is not None and isinstance(e.get("cut_from"), int):
            again.setdefault("cut_from", e["cut_from"])
        return again
    except Exception:                                         # noqa: BLE001 - one bad entry costs only itself
        return None


def settle(jd_dir: pathlib.Path, board: dict, today: str | None = None) -> dict:
    """Put the store and the board beside it back in step AFTER A REBASE (or a
    merge) joined one side's board to both sides' ads. `board` is changed in
    place (the marks alone); the caller writes it.

    WHY (merged review, 2026-12-24, driven through a real stopped rebase). A
    crawl takes about 2.5 hours. If ads are pushed to main meanwhile, the
    crawl's commit is replayed onto them: board.json is the crawl's own copy,
    with no `jd_chars` for the ads main gained. problems() then fails, the
    self-test holds it, and every later job opens with that self-test - the
    refresh too, before it crawls, so nothing repaired it until a person did.
    git can also join two edits of one ad file with no conflict at all, so this
    is asked after EVERY rebase, not only after one the resolver settled.

    What it does, in the order of what is least: nothing where problems() is
    already empty; else the marks alone; else the files too, by plan()'s own
    rules with no fresh rows - an entry stays while a posting on the board has
    its address or one of its ids, a posting is in one entry (the one at its
    own address, else the later reading), an entry two titles share is dropped
    (whose words they were is no longer known, and the reader asks again), and
    an ad whose job is off a crawl's board leaves (rule 4). On a board redrawn
    since its crawl those last stay, as they do for a redraw.

    Returns {"marks": the board changed, "wrote", "removed": files,
    "dropped": ads, "left": what problems() still says}.
    """
    today = today or dt.date.today().isoformat()
    out = {"marks": False, "wrote": 0, "removed": 0, "dropped": 0, "left": problems(jd_dir, board, today)}
    if not out["left"]:
        return out
    postings = [p for p in (board.get("postings") or []) if isinstance(p, dict)]
    before = [p.get(MARK) for p in postings]
    mark(postings, load_all(jd_dir))
    out["left"] = problems(jd_dir, board, today)
    if out["left"]:
        was = load_all(jd_dir)
        url = {(p.get("company_id"), p.get("id")): p.get("url") or "" for p in postings}
        title = {(p.get("company_id"), p.get("id")): p.get("title") for p in postings}
        one: dict[str, dict] = {}
        for cid, ads in was.items():
            good = {k: g for k, g in ((k, _sound_entry(e, today)) for k, e in ads.items()) if g is not None}
            owner: dict[str, tuple] = {}
            for k, e in good.items():
                for i in e.get("ids") or ():
                    u = url.get((cid, i))
                    rank = (u is not None and k in (u, f"{u}#{i}"), str(e.get("read_on") or ""), k)
                    owner[i] = max(owner.get(i, rank), rank)
            kept = {k: dict(e, ids=sorted(i for i in set(e.get("ids") or ()) if owner[i][2] == k))
                    for k, e in good.items()}
            one[cid] = {k: e for k, e in kept.items() if e["ids"]}
        first = write({cid: body(ads) for cid, ads in one.items() if ads}, jd_dir)
        docs = plan(jd_dir, postings, (), today)["docs"]
        for cid, ads in docs.items():
            for k in [k for k, e in ads.items() if len({title.get((cid, i)) for i in e["ids"]}) > 1]:
                del ads[k]
        if isinstance(board.get("redrawn"), dict):
            for cid, ads in one.items():
                for k, e in ads.items():
                    if k not in docs.get(cid, {}) and not any((cid, i) in url for i in e["ids"]):
                        docs.setdefault(cid, {})[k] = e
        docs = {cid: ads for cid, ads in docs.items() if ads}
        then = write({cid: body(ads) for cid, ads in docs.items()}, jd_dir)
        mark(postings, docs)
        out["wrote"], out["removed"] = first[0] + then[0], first[1] + then[1]
        out["dropped"] = sum(len(a) for a in was.values()) - sum(len(a) for a in docs.values())
        out["left"] = problems(jd_dir, board, today)
    out["marks"] = before != [p.get(MARK) for p in postings]
    return out


def main() -> int:
    check = "--check" in sys.argv[1:]
    try:
        board = json.loads((ROOT / "data" / "board.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("no data/board.json to read the store against", file=sys.stderr)
        return 1
    if "--reclean" in sys.argv[1:]:
        bodies, changed, refused = reclean(DIR)
        print(f"data/jd under today's rules: {changed:,} ad(s) change, {refused:,} may no longer be kept")
        if "--write" not in sys.argv[1:]:
            print("(dry run: nothing written)")
        elif bodies or refused:
            wrote, gone = write(bodies, DIR)
            print(f"wrote {wrote} file(s), removed {gone}; run quick_rebuild.py --write to re-mark the board")
        return 0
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
