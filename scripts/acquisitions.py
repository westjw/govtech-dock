#!/usr/bin/env python3
"""Companies whose job board belongs to somebody else, and probably to a parent.

WHY THIS NEEDED MORE THAN IT HAD

The Acquisitions queue already held 59 rows, every one saying the same thing:
"the slug does not match the name; likely someone else's board". That is a
suspicion, and a queue of 59 identical suspicions with no evidence attached is
a queue nobody works.

There are two much stronger signals available, and both are cheap:

  WHAT THE BOARD CALLS ITSELF. Greenhouse stamps company_name on every job.
  Prepared's board says "Axon" - because Axon acquired them - and ParkHub's
  says "JustPark". That is not a suspicion, it is the employer's own claim
  about who they are.

  WHERE THE CAREERS PAGE ENDS UP. Simpleview's redirects to granicus.com.
  An acquired company's careers page stops being theirs, and the final host
  after redirects says so without anybody having to read anything.

THE DECISION THIS QUEUE IS FOR, WHICH IS NOT "delete the board"

CLAUDE.md's rule is never to point a company at its parent's board, because
doing so reports the parent's requisitions as the subsidiary's. But the answer
is not always to unwire it. Three outcomes, and they are genuinely different:

  KEEP AND LABEL - the board really does carry this company's roles among
  others. The card then says "these roles are posted on Axon's board, who
  acquired them, and some may not be Prepared roles", which is true and
  useful.
  UNWIRE - the board is entirely the parent's and none of it is theirs. The
  company goes back to having no board, which is honest.
  NOT AN ACQUISITION - the slug is just odd. Vision Government Solutions
  uses "vgsi"; that is their own shorthand and nothing is wrong.

Recording which of those it is means the next sweep stops asking.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RULED = DATA / "acquisition_rulings.json"


def _read(p: pathlib.Path, default):
    return json.loads(p.read_text()) if p.exists() else default



def _brand_changed(url: str | None, final: str | None) -> bool:
    import link_check
    return bool(url and final) and link_check.brand_changed(url, final)


def _logo_families() -> dict:
    """Companies whose logo file is byte-identical to another company's.

    A shared image is one of three things and only one of them is interesting:
    a duplicate company record, a hosting platform's default icon, or a PARENT
    whose brand the subsidiary now serves. The third is an acquisition, and the
    URL the image came from usually names which company is the parent -
    AmpliFund's logo was fetched from eunasolutions.com, Adashi Systems' from
    versaterm.com. That is not an inference about the logo, it is the
    subsidiary's own site handing over the parent's asset.

    Weaker than "the board calls itself X" and weaker than a redirect, because
    a favicon CDN or a shared template can produce the same collision. So it
    is ranked last, and it says what it saw rather than what it concluded.

    Returns {company_id: {"parent": name-ish, "shared_with": [ids], "url": u}}.
    """
    import hashlib
    import re
    logos = ROOT / "assets" / "logos"
    if not logos.exists():
        return {}
    log = _read(DATA / "logo_log.json", {})
    by_hash: dict[str, list[str]] = {}
    for f in logos.glob("*.*"):
        try:
            h = hashlib.sha256(f.read_bytes()).hexdigest()
        except OSError:
            continue
        by_hash.setdefault(h, []).append(f.stem)

    out = {}
    for ids in by_hash.values():
        if len(ids) < 2:
            continue
        e = log.get(sorted(ids)[0]) or {}
        url = e.get("url") or e.get("note") or ""
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        host = re.sub(r"^www\.", "",
                      (re.match(r"https?://([^/]+)", url) or ["", ""])[1])
        stem = host.split(".")[0].lower()
        # which of the sharers OWNS that domain - that is the parent, and if
        # none of them do, this is a CDN or a template and not a family
        owner = next((i for i in ids
                      if stem and stem == i.replace("-", "").lower()[:len(stem)]
                      and len(stem) > 3), None)
        if not owner:
            continue
        for cid in ids:
            if cid == owner:
                continue
            out[cid] = {"parent": owner, "shared_with": sorted(ids),
                        "url": url, "host": host,
                        "same_company": _same_company(cid, owner)}
    return out


# Corporate suffixes and product qualifiers that do not distinguish one
# company from another. "zoll-data-systems" and "zoll-medical" are one firm
# recorded twice; "cartegraph" and "opengov" are two firms, one of which
# bought the other.
_NOISE = ("com", "inc", "llc", "ltd", "corp", "group", "holding", "holdings",
          "technologies", "technology", "tech", "systems", "system",
          "solutions", "software", "medical", "data", "public", "security",
          "sector", "by", "the")


def _same_company(a: str, b: str) -> bool:
    """Are these two ids the same firm under two spellings?

    The logo test finds acquisitions AND duplicate records, and they are
    different problems for different queues: an acquisition needs a ruling
    about whose board it is, a duplicate needs a merge. Filing a duplicate as
    an acquisition asks a person the wrong question and leaves the extra
    record in the company count either way.

    Same firm if, once corporate noise is dropped, one name's words are a
    subset of the other's: zoll-medical / zoll-data-systems -> {zoll} both
    ways. Not the same if each keeps a distinct word: cartegraph / opengov.
    """
    def core(x):
        return {w for w in x.split("-") if w and w not in _NOISE}
    ca, cb = core(a), core(b)
    if not ca or not cb:
        return False
    return ca <= cb or cb <= ca


def evidence_for(cid: str) -> dict:
    """Everything already gathered about this company's board, in one place.

    Read from files rather than fetched, because a queue that makes 60 network
    calls to render is a queue that times out. The sweeps write these; this
    only collects them.
    """
    out = {}
    # THE LOGO FETCHER IS AN ACQUISITION DETECTOR AND NOBODY WAS READING IT.
    # It refuses a logo when a company's own domain redirects somewhere that
    # serves a different brand - "redirects to www.tylertech.com - a different
    # brand, not taken" - because taking that image would put Tyler's mark on
    # VendEngine's card. That refusal is the same fact this queue exists for,
    # arrived at from the other direction: a company whose website is now
    # somebody else's website has usually been bought. Eight were sitting in
    # logo_log.json unread, including four whose parent is not in the dataset
    # at all.
    for lid, e in (_read(DATA / "logo_log.json", {}) or {}).items():
        if lid != cid or not isinstance(e, dict):
            continue
        note = e.get("note") or ""
        if "different brand" in note:
            m = re.search(r"redirects to (\S+)", note)
            if m:
                out.setdefault("redirect", {"to": m.group(1).rstrip(" -"),
                                            "from": "their own website"})
    # THE WEEKLY LINK CHECK SEES THE SAME FACT, FRESH. link_check.py fetches
    # every company's website live, and one that now lands on a different
    # NAME - cartegraph.com on opengov.com, aclara.com on hubbell.com - is the
    # redirect this queue is built on. A new address for the same name
    # (automotus.co -> automotus.ai) is not a purchase and is left out.
    import link_check
    for row in ((_read(DATA / "link_health.json", {}) or {}).get("links") or {}).get(cid, []):
        to = link_check.moved_to(row)
        if row.get("field") == "website" and _brand_changed(row.get("url"), to):
            out.setdefault("redirect", {"to": to, "from": "their own website"})
    fam = _logo_families().get(cid)
    if fam:
        out["logo_family"] = fam
    for row in _read(DATA / "board_audit.json", []):
        if row.get("id") == cid:
            out["identity"] = row.get("identity")
            out["identity_why"] = row.get("identity_why")
            out["board_calls_itself"] = row.get("board_calls_itself")
            out["redirect"] = row.get("redirect")
            out["slug_tell"] = row.get("slug_tell")
            out["postings"] = row.get("postings")
    for row in _read(DATA / "embedded_ats.json", []):
        if row.get("id") == cid and row.get("identity") == "MISMATCH":
            out.setdefault("board_calls_itself", row.get("board_calls_itself"))
            out.setdefault("identity_why", row.get("identity_why"))
            out.setdefault("postings", row.get("postings"))
            out["titles"] = row.get("titles") or []
    # A FIFTH DIRECTION: THE COMPANY'S OWN SITE NAMES SOMEBODY ELSE. The four
    # above all read the BOARD - whose slug, whose redirect, whose logo. This
    # one reads the company's own pages, which is a different question arriving
    # at the same answer: cartegraph.com says OpenGov 154 times and Cartegraph
    # none, ecivis.com says Euna 294 times, parkhub.com says JustPark 84.
    #
    # IT IS EVIDENCE, NOT A VERDICT, and it is deliberately the weakest of the
    # five for ranking: a rebrand, a shared parent marketing site and a genuine
    # acquisition all look like this, and only a person can tell them apart.
    # site_identity.py holds the measurement and its own reasons for refusing
    # the rows where nothing readable dominates.
    for row in _read(DATA / "site_identity.json", {}).get("rows", []):
        if row.get("id") != cid or row.get("kind") != "names_another_company":
            continue
        named = row.get("names_instead") or []
        if named:
            out["site_names"] = {"who": named[0][0], "times": named[0][1],
                                 "also": [w for w, _ in named[1:]],
                                 "fetched_on": row.get("fetched_on")}
    return out


# Subdomains that are the ATS or a careers host, not the company's name.
_SUBS = {"careers", "career", "jobs", "job", "www", "apply", "recruiting",
         "hire", "talent", "work"}

# Hosts that belong to an applicant tracking system rather than an employer.
# A company on Greenhouse is not a company owned by Greenhouse.
_ATS_HOSTS = ("greenhouse", "lever", "ashby", "workable", "recruitee", "breezy",
              "smartrecruiters", "bamboohr", "workday", "rippling", "jazzhr",
              "icims", "paylocity", "oracle", "trinethire", "gusto", "jobscore",
              "ycombinator", "myworkdayjobs", "applytojob", "dayforce", "ukg",
              "adp", "paycom", "clearcompany", "teamtailor", "personio",
              "linkedin", "indeed", "paycor", "hrmdirect", "jobvite", "lensa", "gem", "hirebridge", "applicantpro", "isolvedhire", "pinpoint", "zohorecruit", "comeet", "trakstar", "recruiterbox", "successfactors", "sapsf",
              "eightfold")


def _registrable(host: str) -> str:
    """The name part of a host, past careers./jobs./www.

    The first version of this took the first segment, so careers.fortive.com
    read as "careers" and half a dozen companies came out owned by a company
    called Careers In Government. The name is the second-to-last label.
    """
    parts = [x for x in (host or "").lower().split(".") if x not in _SUBS]
    return parts[-2] if len(parts) >= 2 else (parts[0] if parts else "")


def exhibits(company: dict) -> bool:
    """Does this company stand at a conference under its own name?

    THE OWNER'S OWN TEST, in his words: "who has the booth at the conference?
    Cartegraph or OpenGov?" A company that exhibits is trading under its own
    name in this market and keeps its own page. One that does not, whose
    parent does, is the absorbed case.

    Read off the record's conference history rather than asked of anybody:
    intake stamps `source` with the event a company came off, so a digit in it
    means a dated conference.
    """
    if company.get("conference"):
        return True
    return any(ch.isdigit() for ch in str(company.get("source") or ""))


def owner_by_domain(company: dict, by_name: list) -> dict | None:
    """Another company on this board whose name owns this one's careers domain.

    Cartegraph's careers page is opengov.com/careers and OpenGov is on this
    board, which is a far stronger signal than a slug that merely looks odd -
    it is the parent naming itself in the url we already fetch every night.

    Refuses an ATS host, because a company on Greenhouse is not owned by
    Greenhouse, and refuses a match shorter than five characters so a
    two-letter name cannot swallow a real one.
    """
    ref = str((company.get("ats") or {}).get("ref") or "")
    m = re.search(r"https?://([^/]+)", ref)
    if not m:
        return None
    host = m.group(1).replace("www.", "").lower()
    if any(h in host for h in _ATS_HOSTS):
        return None
    root = _registrable(host)
    nk = re.sub(r"[^a-z0-9]", "", company["name"].lower())
    if not root or len(root) < 4 or root in nk or nk[:6] in root:
        return None                       # their own domain, or too short
    for kk, other in by_name:
        if len(kk) < 5 or other["id"] == company["id"]:
            continue
        if kk == root or kk.startswith(root) or root.startswith(kk):
            return other
    return None


def _suggest(company: dict, by_name: list) -> str:
    """What the booth test says, in a phrase. Never a write.

    The owner's rule: a company standing at a conference under its own name is
    a standalone and keeps its page; one that does not, while its parent does,
    has been absorbed and belongs inside the parent as a brand - where it
    keeps its name, its website and its description, and still answers a
    search for itself.
    """
    own = owner_by_domain(company, by_name)
    if not own:
        return ""
    mine, theirs = exhibits(company), exhibits(own)
    if mine and theirs:
        return "both exhibit - keep both, label whose board it is"
    if mine:
        return "they exhibit and the parent does not - keep theirs"
    if theirs:
        return f"only {own['name']} exhibits - looks absorbed, fold in as a brand"
    return "neither exhibits - needs a look"


def q_acquisitions(companies, board) -> list:
    """Boards that look like they belong to a parent, strongest evidence first.

    Ordered so the ones with a name to point at come before the ones with only
    a strange slug: "the board says Axon" is a different quality of fact from
    "the slug is not the name", and a person should meet them in that order.
    """
    ruled = _read(RULED, {})
    dismissed = _read(DATA / "admin_dismissed.json", {})
    live = {o["id"]: o for o in board.get("organizations", [])}
    by = {c["id"]: c for c in companies}

    # Longest name first, so a short one cannot swallow a real match.
    by_name = sorted(((re.sub(r"[^a-z0-9]", "", c["name"].lower()), c)
                      for c in companies), key=lambda t: -len(t[0]))

    seen, out = set(), []
    def add(cid, source):
        if cid in seen or cid in ruled:
            return
        if f"acquisitions:{cid}" in dismissed \
                or cid in (dismissed.get("acquisitions") or {}):
            return
        c = by.get(cid)
        if not c:
            return
        seen.add(cid)
        ev = evidence_for(cid)
        o = live.get(cid, {})
        # how sure we are, and it is worth being explicit rather than sorting
        # by a number nobody can interpret
        if ev.get("board_calls_itself"):
            strength, says = "named", (
                f'their board calls itself "{ev["board_calls_itself"]}"')
        elif ev.get("redirect"):
            # name the page that actually redirected. A careers page pointing
            # at a parent is ordinary - lots of groups run one board - but the
            # company's OWN homepage serving somebody else's brand is a much
            # stronger claim, and calling both "their careers page" would flatten
            # the difference and mislabel the evidence a person is ruling on.
            whose = ev["redirect"].get("from") or "their careers page"
            strength, says = "redirect", (
                f'{whose} ends up on {ev["redirect"]["to"]}')
        elif ev.get("logo_family"):
            f = ev["logo_family"]
            others = [x for x in f["shared_with"] if x != cid]
            strength, says = "logo", (
                f'their logo is the same file as {", ".join(others)}, '
                f'and it was fetched from {f["host"]}')
        elif owner_by_domain(c, by_name):
            # THE PARENT NAMING ITSELF IN THE URL WE ALREADY FETCH. Stronger
            # than a strange slug and weaker than the board calling itself
            # something: Cartegraph's careers page is opengov.com/careers and
            # OpenGov is on this board.
            own = owner_by_domain(c, by_name)
            strength, says = "domain", (
                f'their careers page is on {own["name"]}\u2019s domain, '
                f'and {own["name"]} is on this board too')
        else:
            strength, says = "slug", (
                f'the board slug is "{(c.get("ats") or {}).get("ref")}", '
                f'which is not their name')
        out.append({
            "id": cid, "name": c["name"], "source": source,
            "description": c.get("description"), "website": c.get("website"),
            "ats": c.get("ats"), "parent": c.get("parent"),
            "board_owner": c.get("board_owner"),
            "open_roles": o.get("open_roles", 0),
            "strength": strength, "says": says,
            # THE BOOTH TEST, on the row, because it is the owner's own rule
            # and it decides the outcome: "who has the booth at the
            # conference?" A company that exhibits under its own name keeps
            # its page; one that does not, whose parent does, is absorbed.
            "exhibits": exhibits(c),
            "owner_by_domain": (owner_by_domain(c, by_name) or {}).get("name"),
            "owner_exhibits": exhibits(owner_by_domain(c, by_name) or {}),
            # A SUGGESTION, never a ruling. Nothing here writes; the call is
            # still a person's, and the two ownership outcomes still refuse
            # without a named parent.
            "suggests": _suggest(c, by_name),
            "titles": (ev.get("titles") or [])[:5],
            "postings_on_that_board": ev.get("postings"),
        })

    for row in _read(DATA / "board_audit.json", []):
        add(row.get("id"), "audit")
    for row in _read(DATA / "embedded_ats.json", []):
        if row.get("identity") == "MISMATCH":
            add(row.get("id"), "embedded")
    for lid, e in (_read(DATA / "logo_log.json", {}) or {}).items():
        if isinstance(e, dict) and "different brand" in (e.get("note") or ""):
            add(lid, "website-redirect")
    import link_check
    for lid, rows in ((_read(DATA / "link_health.json", {}) or {}).get("links") or {}).items():
        if any(r.get("field") == "website"
               and _brand_changed(r.get("url"), link_check.moved_to(r)) for r in rows):
            add(lid, "website-moved")
    for lid, f in _logo_families().items():
        # a duplicate record is the Duplicates queue's job, not this one
        if not f.get("same_company"):
            add(lid, "logo-family")
    sus = _read(DATA / "ats_suspects.json", {})
    items = sus.get("suspects", sus) if isinstance(sus, dict) else sus
    if isinstance(items, dict):
        items = [{"id": k, **v} for k, v in items.items()]
    for i in items or []:
        add(i.get("id"), "slug")
    # A FIFTH DIRECTION: the careers page sits on a domain belonging to
    # another company on this board. Cartegraph's is opengov.com/careers and
    # OpenGov is here too, which is the parent naming itself in a url we
    # already fetch every night - stronger than a slug that merely looks odd,
    # and it surfaces companies no other detector sees. Fifteen of the twenty
    # this finds were reachable by none of the four above.
    for c in companies:
        if owner_by_domain(c, by_name):
            add(c["id"], "domain")

    rank = {"named": 0, "redirect": 1, "domain": 2, "logo": 3, "slug": 4}
    out.sort(key=lambda r: (rank[r["strength"]], -(r["open_roles"] or 0)))
    return out


def rule(company_id: str, outcome: str, parent: str = "", why: str = "",
         by: str = "owner") -> dict:
    """outcome is keep | unwire | not_acquired."""
    if outcome not in ("keep", "unwire", "not_acquired"):
        raise ValueError("outcome must be keep, unwire or not_acquired")
    ruled = _read(RULED, {})
    ruled[company_id] = {"outcome": outcome, "parent": parent.strip(),
                         "why": why.strip(), "by": by,
                         "on": dt.date.today().isoformat()}
    RULED.write_text(json.dumps(ruled, indent=1, sort_keys=True) + "\n")
    return ruled[company_id]


def main() -> int:
    companies = json.loads((DATA / "companies.json").read_text())
    board = json.loads((DATA / "board.json").read_text())
    rows = q_acquisitions(companies, board)
    named = [r for r in rows if r["strength"] == "named"]
    red = [r for r in rows if r["strength"] == "redirect"]
    logo = [r for r in rows if r["strength"] == "logo"]
    slug = [r for r in rows if r["strength"] == "slug"]
    print(f"{len(rows)} boards that may belong to a parent\n")
    if named:
        print(f"THE BOARD NAMES SOMEBODY ELSE ({len(named)}) — the employer's "
              f"own claim, not our guess:")
        for r in named:
            print(f"  {r['name'][:26]:28} {r['says']}"
                  f"   [{r['open_roles']} roles on our board]")
    if red:
        print(f"\nTHEIR PAGE GOES SOMEWHERE ELSE ({len(red)}) - the line says which page:")
        for r in red:
            print(f"  {r['name'][:26]:28} {r['says']}")
    if logo:
        print(f"\nTHEY WEAR SOMEBODY ELSE'S LOGO ({len(logo)}) — the same image "
              f"file, fetched from that company's domain:")
        for r in logo:
            print(f"  {r['name'][:26]:28} {r['says'][:74]}")
    print(f"\nONLY A STRANGE SLUG ({len(slug)}) — weakest, and most of these "
          f"will be nothing:")
    for r in slug[:12]:
        print(f"  {r['name'][:26]:28} {r['says'][:70]}")
    if len(slug) > 12:
        print(f"  ... and {len(slug) - 12} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
