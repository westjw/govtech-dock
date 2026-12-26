#!/usr/bin/env python3
"""The ad on a posting page nobody built for a machine: a company's own site.

    page_ad.posting_ad(page, title, others)      the ad of a page that is one posting's own
    page_ad.sections(page, titles)               {title: ad} of a careers page that prints
                                                 every ad on itself, one under another

WHY. After the fill and the first night's batch of 2026-12-24, 114 of the 157
company-site postings asked had their whole ad on the page and no schema.org
JobPosting block, so read_descriptions filed nothing for them ("no ad on the
page"). The owner asked for the ad of every job. And 129 more postings share
their address with others, because the careers page IS the posting: some of
those pages print every ad on themselves.

THE RULE BOTH HALVES KEEP: "NOT READ" IS ALWAYS BETTER THAN A WRONG AD. One
job's description under another's title, a list of openings, a cookie notice or
an error page shown as "the full ad" is a false statement on a public page; an
ad we do not have is a sentence saying so. So nothing here is a best guess.
Everything below refuses, by name (NoAd, NotThisPosting, Closed):

  THE PAGE MUST SAY IT IS THIS POSTING. The title, in the page's own heading
  (an <h1>, or a lower heading or a line of its own where the document's
  <title> says it too). Same words, whatever the case, dashes and punctuation;
  words may be added or missing at an end (a place, "(m/f/d)", a department
  the list ran into the title) but never one that makes it another job
  (_LEVEL: "Senior", "Manager", "II"...), and never where the heading is
  another open title of the company's ("Account Executive, Federal"; _is_theirs).

  WHAT FOLLOWS THE TITLE MUST READ AS A JOB AD: two or more of the things only
  an ad says (SIGNS: what you will do, what you need, years of experience, what
  is paid, who may apply...) and MIN_AD characters. A teaser that ends in
  "read more" (in its text, or as a link under it), a posting whose own page
  says it has closed (above the title, under it or after the ad), an application
  form with no ad, a not-found page: none of them passes.

  IT MUST NOT BE A LIST. Other openings of the same company standing on a line
  of their own inside the text mean the reader is holding a list.

WHAT IS LEFT OUT: navigation, footers, forms, buttons, dialogs, cookie and
consent boxes, share rows, breadcrumbs, "other openings" (_OUT_TAGS, _OUT_NAME,
_STOP), and whatever comes after the last block that reads as part of the ad
and outside its container (a "ready to get started?" banner). What a page
hides (hidden, display:none, aria-hidden) is left out too on a posting's own
page. On a careers page it is not: a closed accordion is how such a page
prints an ad, and a person opens it with a click.

The shape (blank lines, "- ", "## ") is ats.plain_html's: this module chooses
WHICH markup is the ad and never how markup becomes text. Pure: no request, no
file, no model.
"""
from __future__ import annotations

import html as html_lib
import html.parser
import pathlib
import re
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ats                                                  # noqa: E402


class NoAd(Exception):
    """The page answered and no text on it reads as this posting's ad."""


class NotThisPosting(Exception):
    """The page does not say that it is this posting's."""


class Closed(Exception):
    """The page itself says the posting has closed."""


# The least an ad found this way may be. jd_store.MIN_CHARS (200) is the floor
# for a field a board calls the description; here nothing calls it that.
MIN_AD = 450
# ...and where the page's own markup shows the text is everything it has on the
# job (a box opened under its title: _opens)
MIN_SHORT = 200
# A page longer than this is not read (one real page measured was 1.1 MB, most
# of it script, which is gone before this is asked).
MAX_PAGE = 1_500_000
MAX_NODES = 60_000
# ...nor one nested deeper than this: 95 real pages went 37 deep at most, and
# the time this reader takes grows with depth times nodes.
MAX_DEPTH = 300
# A page that says the title on more lines than this is no one posting's page
# (each is tried in turn, so it is also what bounds the work on a hostile one).
MAX_SAID = 12

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
         "source", "track", "wbr"}
_OUT_TAGS = {"nav", "footer", "aside", "button", "select", "textarea", "dialog", "iframe", "video",
             "audio", "object", "canvas", "map", "label", "input", "script", "style", "noscript",
             "template", "svg", "head", "title", "figure", "picture"}
_OUT_ROLES = {"navigation", "contentinfo", "dialog", "alertdialog", "search", "menu", "menubar", "banner"}
# a class or an id that names furniture, as whole words of it ("cookie-bar",
# "site_footer", "relatedJobs"); never "header" or "modal", which hold real ads
_OUT_NAME = re.compile(
    r"(?<![a-z])(?:cookies?|consent|gdpr|onetrust|cookiebot|breadcrumbs?|newsletter|subscribe|"
    r"social(?:[-_ ]?(?:share|links?|icons?|media))?|share(?:[-_ ]?(?:this|bar|buttons?|links?|icons?))|sharing|"
    r"addtoany(?:[-_ ]\w+)*|sharedaddy|related|similar[-_ ]?(?:jobs|posts|roles|positions)|"
    r"(?:other|more)[-_ ]?(?:jobs|roles|positions|openings)|"
    r"navbar|nav|navigation|megamenu|offcanvas|site[-_ ]?footer|page[-_ ]?footer|footer|"
    r"skip[-_ ]?link|screen[-_ ]?reader[-_ ]?text|sr[-_ ]only|visually[-_ ]?hidden)(?![a-z])", re.I)
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_BLOCKS = {"p", "div", "li", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
           "section", "article", "blockquote", "table", "thead", "tbody", "header", "main", "body",
           "dl", "dt", "dd", "details", "summary", "form", "fieldset", "pre", "hr", "br"}
_HEADS = {"h1", "h2", "h3", "h4", "h5", "h6"}

# What only an ad says. Each is one kind of thing; an ad has two or more.
SIGNS = {
    "duties": re.compile(r"\b(?:responsibilit(?:y|ies)|responsible for|duties|what you(?:['\u2019]| wi)ll (?:do|be doing|own)|"
                         r"you will (?:be|own|lead|work|build|help|have)|in this role|the (?:role|opportunity)\b|"
                         r"role overview|(?:position|job|role) (?:summary|overview|description|purpose)|"
                         r"day[- ]to[- ]day|reports? to|we(?:['\u2019]re| are) (?:looking for|seeking|hiring))", re.I),
    "needs": re.compile(r"\b(?:requirements?|qualifications?|what you(?:['\u2019]ll)? (?:bring|need)|who you are|"
                        r"you have|must[- ]have|nice[- ]to[- ]have|(?:required|preferred|key) skills|skills (?:and|&)|"
                        r"what we(?:['\u2019]re| are)? look(?:ing)? for|bachelor|degree in|ideal candidate|"
                        r"successful candidate|proficien(?:t|cy)|ability to)\b", re.I),
    "years": re.compile(r"\b(?:\d{1,2}\s*\+?|\w+)\s*(?:\(\d+\)\s*)?(?:[-\u2013]|to\s*)?\s*\d{0,2}\s*\+?\s*years?\b"
                        r"[^.\n]{0,60}\bexperience\b|\bexperience (?:in|with|as|working)\b", re.I),
    "paid": re.compile(r"\b(?:salary|compensation|benefits|401\s?\(?k\)?|paid time off|pto|health insurance|"
                       r"dental|bonus|equity|commission|per (?:hour|year|annum)|annual leave|holidays?)\b", re.I),
    "terms": re.compile(r"\b(?:full[- ]time|part[- ]time|employment type|job type|contract type|equal opportunity|"
                        r"(?:on|authori[sz]ed) to work|how to apply|to apply|send (?:us )?(?:your|a) (?:resume|cv)|"
                        r"cover letter|your (?:resume|cv|application)|reasonable accommodation|"
                        r"background check|travel (?:up to|required))\b", re.I),
}
# Words that make a title another job's: never a word one side has and the
# other has not.
_LEVEL = set("senior sr junior jr lead principal staff chief head director manager supervisor "
             "vp vice president intern internship trainee associate assistant deputy executive "
             "coordinator specialist analyst engineer developer architect consultant administrator "
             "representative technician officer entry mid i ii iii iv v 1 2 3 4 5".split())
_NOUN = r"(?:position|job|role|vacancy|opening|posting|opportunity|listing|requisition)"
_SOON = r"(?:(?:now|already|since|recently|currently|been) ){0,3}"
_CLOSED = re.compile(rf"\b(?:{_NOUN} (?:has|is|was) {_SOON}(?:filled|closed|expired|no longer (?:available|open|active)|"
                     # ("this role is not open to applicants outside the state"
                     # is an open job's own sentence)
                     r"not (?:currently |now )?(?:open|available|active)(?! (?:to|for|in|as|with|at|on|outside|until)\b))|"
                     r"no longer (?:accepting (?:applications|applicants)|available|taking applications)|"
                     r"not (?:currently |now )?(?:accepting|taking) (?:new )?applications|"
                     rf"applications? (?:for this {_NOUN} )?(?:(?:are|is|have|has) )?{_SOON}closed|"
                     rf"(?:this|the) {_NOUN} expired)\b", re.I)
# ...as a line of its own, where the words are only these ("Position filled")
_CLOSED_LINE = re.compile(rf"^(?:(?:this|the) )?{_NOUN} (?:now |already )?(?:filled|closed|expired)\W*$|"
                          rf"^(?:{_NOUN} )?status\W{{1,3}}(?:filled|closed|expired|inactive)\W*$", re.I)
# "open until the position is filled" says the job is open
_UNTIL = re.compile(r"\b(?:until|till|when|once|if|unless|after|before|as soon as|whether)\s+(?:(?:the|this|a|an|our|all)\s+)?$",
                    re.I)
# The longest line that is a notice and not a paragraph about something else.
NOTICE = 160
_MISSING = re.compile(r"\b(?:404|page (?:not|cannot be|can['\u2019]t be) found|not found|access denied|"
                      r"just a moment|sign in to|log ?in to (?:view|continue)|are you a robot|"
                      r"enable javascript)\b", re.I)
_TEASER = re.compile(r"(?:\u2026|\.\.\.|\[\u2026\]|read more|learn more|see more|continue reading|"
                     r"(?:view|see|read) (?:the )?(?:full )?(?:job|details|more|(?:job |role )?(?:description|posting)))\W*$", re.I)
# ...and as a line, a link or a button of its own under the text: the rest of
# the ad is a click away (_judge), or a short box is not the whole of it (sections)
_MORE = re.compile(r"^(?:(?:click|tap)(?: here)? to )?(?:read|learn|see|view|show|find out)\b.{0,12}\b"
                   r"(?:more|details|job|role|position|full .{0,30}|(?:job |role |position )?(?:description|posting|listing))\W*$"
                   r"|^(?:read|learn|see|find out) more (?:about|on) (?:this|the) (?:job|role|position|opportunity|vacancy|opening)\W*$"
                   r"|^(?:more (?:info|information|details)|(?:job )?details|full (?:job )?(?:description|details)|"
                   r"continue reading)\W*$", re.I)
# A line that ends the ad: everything from here on is the page's, not the job's.
_STOP = re.compile(
    r"^(?:application form|required\W{0,2}\*|we['\u2019]ve received your resume.{0,40}|(?:attach|paste) (?:your )?resume|"
    r"(?:\d+\W{0,4})?job (?:application )?form|job application(?: for.{0,100})?|start your application|"
    r"(?:all|our|see|view|browse|explore|more|other|current|related|similar|additional|latest)"
    r"(?: (?:all|our|other|more|current))* "
    r"(?:open |job |career )*(?:positions?|jobs?|roles?|openings?|vacancies|opportunities|careers|posts|news|articles)"
    r"(?: (?:at|with|in|here|you may|that) .{0,40})?|(?:create a )?job alerts?|"
    r"related (?:posts|content|resources|articles)|you may also like|previous (?:post|job)|next (?:post|job)|"
    r"leave a (?:reply|comment)|(?:first|last|your|full) name|upload (?:your )?(?:resume|cv)(?: .{0,30})?|"
    r"don['\u2019]t see .{0,80}|(?:.{0,60}\W)?all rights reserved|privacy policy|terms(?: (?:of|and|&) .{0,20})?)"
    r"\s*[!?.:*\u2192>]*$", re.I)
# A line that is a button above or inside the ad and a banner after it: it ends
# the ad only where nothing after it reads as the ad going on (_tidy).
_BUTTON = re.compile(
    r"^(?:apply (?:for|to) (?:this|the) (?:job|position|role|opening|vacancy)(?: (?:now|today|here|online|below))?|"
    r"apply (?:now|online|here|today|below)|submit (?:your|an) application|"
    r"interested in this (?:role|position|job)|"
    r"share (?:this|on|via|the)(?: .{0,30})?|share|"
    r"(?:subscribe|sign up)(?: (?:to|for) .{0,60})?|follow us(?: .{0,30})?|get in touch|contact us|contact info|"
    r"ready to get started)"
    r"\s*[!?.:*\u2192>\u203a]*$", re.I)
# a line that says nothing and is taken out where it stands
_CHAFF = re.compile(
    r"^(?:(?:\u2190|<|\u00ab)?\s*(?:back(?: to)?(?: (?:all|our|the|careers?|jobs?|openings?|positions?|listings?|roles?|list|open|home|page))*|"
    r"return to .{0,30})|(?:quick )?apply(?: to (?:this )?role)?|print(?: this.{0,20})?|save(?: job)?|copy link|"
    r"facebook|twitter|linkedin|instagram|x|e-?mail|whatsapp|pinterest|reddit|tweet|home|careers?|jobs?|"
    r"skip to (?:main )?content|learn more|read more|loading.{0,25}|watch (?:the )?video|menu|close|search|posted (?:on|by)?|posted .{1,20} ago|"
    r"[|/\\>\u203a\u00bb\u2022\u00b7*_\-\u2013\u2014.,:;\u200b-\u200d\s]*)\s*[>\u203a\u00bb\u2192]*$", re.I)


# --- the page as a tree ------------------------------------------------------

class Node:
    __slots__ = ("tag", "attrs", "kids", "up", "at", "end", "size", "headed")

    def __init__(self, tag, attrs, up):
        self.tag, self.attrs, self.kids, self.up = tag, attrs, [], up
        self.at = self.end = self.size = 0
        self.headed = False


class _Tree(html.parser.HTMLParser):
    """Forgiving, as pages are: a close tag nobody opened is ignored, one that
    skips open tags closes them, and a <p>, <li>, <tr>, <td>, <option>, <dt> or
    <dd> left open is closed by the next one."""
    _SHUTS = {"li": {"li"}, "p": {"p"}, "tr": {"tr", "td", "th"}, "td": {"td", "th"}, "th": {"td", "th"},
              "dt": {"dt", "dd"}, "dd": {"dt", "dd"}, "option": {"option"}}
    _WALLS = {"ul", "ol", "table", "body", "html", "dl", "select"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.open = [self.root]
        self.n = 0

    def handle_starttag(self, tag, attrs):
        self.n += 1
        if self.n > MAX_NODES:
            raise NoAd("the page has more markup than this reader takes")
        shuts = self._SHUTS.get(tag)
        if tag in _BLOCKS and self.open[-1].tag == "p":
            shuts = (shuts or set()) | {"p"}           # a block ends the paragraph it stands in
        if shuts:
            for i in range(len(self.open) - 1, 0, -1):
                if self.open[i].tag in shuts:
                    del self.open[i:]
                    break
                if self.open[i].tag in self._WALLS or i < len(self.open) - 12:
                    break
        node = Node(tag, {k.lower(): v or "" for k, v in attrs}, self.open[-1])
        self.open[-1].kids.append(node)
        if tag not in _VOID:
            self.open.append(node)
            if len(self.open) > MAX_DEPTH:
                raise NoAd("the page is nested deeper than this reader takes")

    def handle_startendtag(self, tag, attrs):
        # "<div />" opens a div, as a browser reads it; a void tag is itself
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, 0, -1):
            if self.open[i].tag == tag:
                del self.open[i:]
                return

    def handle_data(self, data):
        if data:
            self.open[-1].kids.append(data)


def tree(page: str) -> Node:
    """`page`, as a reader sees it (ats._walk: comments, scripts, templates and
    drawings out), as nodes numbered in page order (`at`..`end`), each with how
    much text it holds (`size`) and whether a heading is in it (`headed`):
    worked out once here, from the leaves up, because asking words() of every
    box that names furniture grew with the square of the nesting."""
    vis = ats._walk(page or "")[0]
    if len(vis) > MAX_PAGE:
        raise NoAd("the page is longer than this reader takes")
    t = _Tree()
    t.feed(vis)
    t.close()
    n, stack = 0, [(t.root, False)]
    while stack:
        node, done = stack.pop()
        if done:
            node.end = n
            node.headed = node.tag in _HEADS
            for k in node.kids:
                if isinstance(k, str):
                    node.size += len(" ".join(k.split())) + (k[:1].isspace() and bool(k.strip()))
                else:
                    node.size += k.size
                    node.headed = node.headed or k.headed
            node.size += node.tag in _BLOCKS and bool(node.size)
            continue
        node.at = n
        n += 1
        stack.append((node, True))
        for k in reversed(node.kids):
            if isinstance(k, Node):
                stack.append((k, False))
    return t.root


def _walk(node: Node):
    """Every node under `node`, itself first, in page order."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(k for k in reversed(n.kids) if isinstance(k, Node))


def words(node: Node) -> str:
    """All the text under a node, on one line."""
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if isinstance(n, str):
            out.append(n)
            continue
        if n.tag in _BLOCKS:
            out.append(" ")
        stack.extend(reversed(n.kids))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _prune(root: Node, hidden_too: bool, keep: set) -> None:
    """Take the page's furniture out of the tree (in place). A node on the way
    to the title (`keep`, by id) is never taken out whole."""
    total = max(1, root.size)
    stack = [root]
    while stack:
        n = stack.pop()
        left = []
        for k in n.kids:
            if isinstance(k, Node) and id(k) not in keep and _furniture(k, hidden_too, total):
                continue
            left.append(k)
            if isinstance(k, Node):
                stack.append(k)
        n.kids = left


def _furniture(n: Node, hidden_too: bool, total: int) -> bool:
    if n.tag in _OUT_TAGS:
        # (a "Read more" drawn as a button inside a link leads to the rest of
        # the ad; one with no link opens what is already on the page)
        return not (n.tag == "button" and n.up is not None and n.up.tag == "a" and _MORE.match(words(n)))
    a = n.attrs
    if (a.get("role") or "").lower() in _OUT_ROLES:
        return True
    if n.tag == "form":
        # a form is the application, unless it is the whole page (ASP.NET wraps
        # every page in one): then what it holds is judged piece by piece
        return n.size < 0.5 * total
    if n.tag == "header" and not n.headed:
        return True
    if hidden_too and ("hidden" in a or (a.get("aria-hidden") or "").lower() == "true"
                       or _HIDDEN_STYLE.search(a.get("style") or "")):
        return True
    name = re.sub(r"([a-z])([A-Z])", r"\1-\2", f"{a.get('class', '')} {a.get('id', '')}")
    # (a container that names furniture and holds half the page is a layout class)
    return bool(name.strip() and _OUT_NAME.search(name)) and n.size < 0.5 * total


# --- titles ------------------------------------------------------------------

# words around a title that are the page's, not the title's ("Job title: X",
# "View & apply for X")
_LABEL = re.compile(r"^\s*(?:(?:job|position|role)(?: title)?|title|vacancy|now hiring|we(?:['\u2019]re| are) hiring)\s*[:\u2013-]\s*"
                    r"|^\s*(?:view\s*(?:&|and)\s*)?apply (?:for|to)\s+", re.I)


def _tokens(s) -> list[str]:
    s = _LABEL.sub("", html_lib.unescape(str(s or ""))).casefold().replace("&", " and ")
    return re.findall(r"[^\W_]+", s)


# what a list runs into a title that is no word of it, and holds a figure
_GLUED = re.compile(r"\bposted\s+(?:\d+|an?)\s+\w+\s+ago\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b|\bmore info\s*$", re.I)


def same_title(ours, theirs) -> bool:
    """Is a heading on the page this posting's title? The same words, or one
    with words added at an end that do not make it another job."""
    a, b = _tokens(_GLUED.sub(" ", str(ours or ""))), _tokens(theirs)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 2 or len(long) > len(short) + 25:
        return False
    if long[:len(short)] == short:
        extra = long[len(short):]
    elif long[-len(short):] == short:
        extra = long[:-len(short)]
    else:
        return False
    # (a list that ran the department, the place and "posted 4 months ago" into
    # the title: only OUR title may carry more than a few words extra)
    if len(extra) > 6 and long is b:
        return False
    return not set(extra) & _LEVEL


def _is_theirs(text, title, others) -> bool:
    """Is a heading that same_title() takes for `title` ANOTHER open title's?
    That title word for word, or with a place added at an end, where it is the
    longer of the two: "Account Executive, Federal" is not "Account Executive"
    with a word added when the company has both open (blind review,
    2026-12-24: 'Field Appraiser' and 'Field Appraiser - RI' are two jobs on
    the board, and a page asked for one title may answer as its sibling's)."""
    a, b = _tokens(title), _tokens(text)
    if a == b:
        return False
    for o in others or ():
        t = _tokens(o)
        if t and t != a and (t == b or (len(t) > len(a) and t in (b[:len(t)], b[-len(t):]))):
            return True
    return False


def says_closed(text: str) -> bool:
    """Do these words say the posting has closed? "Open until the position is
    filled" does not."""
    return any(not _UNTIL.search(text[max(0, m.start() - 40):m.start()]) for m in _CLOSED.finditer(text))


def _notice(lines) -> bool:
    """Is one of these lines a notice that the posting has closed?"""
    return any(len(b) <= NOTICE and (_CLOSED_LINE.match(b) or says_closed(b)) for b in lines)


def _says(title, text) -> bool:
    """Does `text` (a document <title>) carry this title, as whole words?"""
    a, b = _tokens(title), _tokens(text)
    n = len(a)
    return bool(n) and any(b[i:i + n] == a for i in range(len(b) - n + 1))


def _doc_title(page: str) -> str:
    m = re.search(r"<title\b[^<>]*>([^<]{0,400})</title", page or "", re.I)
    return ats._unescape(m.group(1)) if m else ""


def _title_nodes(root: Node, title: str) -> list[Node]:
    """The elements whose whole text is this title, innermost first kept once:
    every heading, and any block that is that one line."""
    out = []
    for n in _walk(root):
        if n.tag in ("#root", "html", "body", "a", "option") or (n.tag not in _BLOCKS and n.tag not in _HEADS
                                                               and n.tag not in ("span", "strong", "b", "em")):
            continue
        t = words(n) if n.end - n.at <= 12 else ""
        if t and len(t) <= 300 and same_title(title, t) and not any(u.tag in _OUT_TAGS for u in _up(n)):
            out.append(n)
            if len(out) > 8 * MAX_SAID:
                return out               # (no one posting's page: posting_ad and sections both refuse)
    # innermost of a nest
    return [n for n in out if not any(m is not n and n.at <= m.at and m.end <= n.end for m in out)]


# --- from nodes back to text -------------------------------------------------

def _markup(node: Node, after: int, before: int) -> str:
    """`node` as markup, only what stands after node number `after` and before
    `before` in page order. Attributes go: ats.plain_html reads tags."""
    out: list[str] = []

    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # (an explicit stack: a page nested thousands deep must not end the run)
    stack: list = [("open", node)]
    here = node.at
    while stack:
        what, x = stack.pop()
        if what == "close":
            out.append(f"</{x}>")
            continue
        if what == "text":
            s, owner = x
            if after <= here < before and owner:
                out.append(esc(s))
            continue
        if what == "at":
            here = x
            continue
        n = x
        if n.at >= before or n.end <= after:
            here = max(here, n.end - 1)
            continue
        here = max(here, n.at)
        if n.tag in _VOID:
            if n.at >= after:
                out.append(f"<{n.tag}>")
            continue
        out.append(f"<{n.tag}>")
        todo: list = []
        for k in n.kids:
            todo.append(("open", k) if isinstance(k, Node) else ("text", (k, True)))
        todo.append(("close", n.tag))
        stack.extend(reversed(todo))
    return "".join(out)


def _lines_of(markup: str) -> list[str]:
    """The shaped text of some markup (ats.plain_html's), line by line."""
    return ats.ad_shape(ats.plain_html(markup)).split("\n")


def _bare(line: str) -> str:
    """A shaped line without its mark."""
    for m in (ats.AD_BULLET, ats.AD_HEADING):
        if line.startswith(m):
            return line[len(m):].strip()
    return line.strip()


# what a short last section may be headed and still be the job's
_LAST_HEAD = re.compile(r"\b(?:locations?|hours|travel|start|clos\w+|dates?|deadline|reference|schedule|pay|salary|"
                        r"compensation|benefits|department|reports?|visa|languages?|education|apply|contact|clearance)\b"
                        r"|\bapply (?:now|at|by|to)\b", re.I)


# a banner's own words, standing last
_LAST = re.compile(r"^(?:next steps?|see it for yourself)\W*$", re.I)
# a number on a line of its own, as a page prints a figure it is proud of
_COUNTER = re.compile(r"^\+?\s?\d[\d.,]*\s?(?:[kmbx%]|bn)?\s?\+?$", re.I)


def _tidy(lines: list[str], title: str) -> list[str]:
    """The ad's lines: up to the first line that ends it (_STOP, or a _BUTTON
    nothing of the ad comes after), without the chaff, without the title said
    again at the top, without a passage printed twice, without the banners
    that follow it inside its own container."""
    out: list[str] = []
    said = 0
    for i, ln in enumerate(lines):
        b = _bare(ln)
        if not b:
            out.append("")
            continue
        if _MORE.match(b) and not ln.startswith(ats.AD_HEADING):
            out.append(ln)               # (kept until _judge has asked whether the ad ends at it)
            continue
        if _STOP.match(b) or _BUTTON.match(b):
            if said >= MIN_AD // 2 and (_STOP.match(b) or not _goes_on(lines[i + 1:])):
                break                    # (above the ad it is a button: "Apply now")
            continue
        mine = _tokens(b) == _tokens(title)
        if mine and said >= MIN_AD and not _goes_on(lines[i + 1:]):
            break                        # the page's own footer names the job again
        if _CHAFF.match(b) or (mine and said < 200):
            continue
        out.append(ln)
        said += len(b)
    out = _once(out)
    # what stands last and is not the ad: a heading with nothing under it, a
    # short headed box that says nothing an ad says ("Testing before the vote:
    # best practices...")
    while True:
        while out and (not out[-1].strip() or out[-1].startswith(ats.AD_HEADING) or _LAST.match(_bare(out[-1]))):
            out.pop()
        h = next((k for k in range(len(out) - 1, 0, -1) if out[k].startswith(ats.AD_HEADING)), None)
        if h is None:
            break
        tail = " ".join(_bare(x) for x in out[h + 1:])
        if len(tail) >= 160 or signs(_bare(out[h]) + " " + tail) or _LAST_HEAD.search(out[h] + " " + tail[:40]):
            break
        del out[h:]
    k = len(out)                         # ("150 +", "Institutions", "2x", ...: the company's counters)
    while k and len(_bare(out[k - 1])) <= 40 and not out[k - 1].startswith((ats.AD_BULLET, ats.AD_HEADING)):
        k -= 1
    counters = [i for i in range(k, len(out)) if _COUNTER.match(out[i].strip())]
    if len(counters) >= 2:
        del out[counters[0]:]
    while out and not out[-1].strip():
        out.pop()
    while out and not out[0].strip():
        out.pop(0)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out))
    return text.split("\n")


def _goes_on(rest: list[str]) -> bool:
    """Does the ad go on after a button? What follows, up to a line that ends
    it, is long enough and reads as an ad by itself."""
    held = []
    for ln in rest:
        b = _bare(ln)
        if _STOP.match(b):
            break
        if b:
            held.append(b)
    text = "\n".join(held)
    got = signs(text)
    return len(text) >= MIN_SHORT and bool(got & {"duties", "needs"}) and len(got) >= 2


def _once(lines: list[str]) -> list[str]:
    """`lines` without a run of three or more printed again word for word (a
    page that draws its ad once for a desk and once for a phone)."""
    full = [k for k, x in enumerate(lines) if x.strip()]
    text = [lines[k] for k in full]
    first: dict[tuple, int] = {}
    drop: set[int] = set()
    i = 0
    while i + 3 <= len(text):
        key = tuple(text[i:i + 3])
        j = first.setdefault(key, i)
        if j == i or sum(map(len, key)) < 60:
            i += 1
            continue
        n = 3
        while i + n < len(text) and text[j + n] == text[i + n]:
            n += 1
        drop.update(range(i, i + n))
        i += n
    gone = {full[k] for k in drop}
    return [x for k, x in enumerate(lines) if k not in gone]


def signs(text: str) -> set[str]:
    return {k for k, rx in SIGNS.items() if rx.search(text)}


def _judge(lines: list[str], title: str, others, opened: bool = False) -> "ats.Ad":
    """The lines as an Ad, or a refusal by name. `opened`: the text is the
    whole of a box a person opens under this title (_opens), so it is all the
    page has to say about the job, and a short one is a short ad: MIN_SHORT
    characters that say one thing an ad says, or list three."""
    # another opening's title on a line of its own: the page's list of the rest
    # after this ad (the ad ends there), or a list this reader is standing in
    names = {tuple(_tokens(o)) for o in others or ()} - {tuple(_tokens(title)), ()}
    hit = next((i for i, ln in enumerate(lines) if tuple(_tokens(_bare(ln))) in names), None)
    if hit is not None:
        if sum(map(len, lines[hit:])) > 0.25 * sum(map(len, lines)):
            raise NotThisPosting("other openings stand inside the text: a list, not a posting")
        lines = lines[:hit]
    # A TEASER ENDS IN A LINK TO THE REST, and the link is usually a line of its
    # own (blind review, 2026-12-24: the test saw only words at the end of the
    # last paragraph, _tidy had already dropped the line, and 538 characters of
    # a longer ad were filed as the whole). A place or a date may stand under it.
    more = max((i for i, ln in enumerate(lines) if _MORE.match(_bare(ln)) and not ln.startswith(ats.AD_HEADING)),
               default=None)
    if more is not None:
        rest = " ".join(_bare(x) for x in lines[more + 1:]).strip()
        if len(rest) < 120 and not signs(rest):
            raise NoAd("a teaser: the text ends where the rest is a click away")
        lines = re.sub(r"\n{3,}", "\n\n", "\n".join(
            x for x in lines if not (_MORE.match(_bare(x)) and _CHAFF.match(_bare(x))))).split("\n")
    shaped = "\n".join(lines).strip()
    flat = "\n".join(b for b in (_bare(ln) for ln in lines) if b)
    if _MISSING.search(flat[:300]) and len(flat) < 1500:
        raise NoAd("an error or a sign-in page")
    told = flat.split("\n")
    if (says_closed(flat[:600]) and len(flat) < 4000) or _notice(told[:8] + told[-3:]):
        raise Closed("the page says the posting has closed")
    if len(flat) < (MIN_SHORT if opened else MIN_AD):
        raise NoAd(f"{len(flat)} characters under the title")
    if _TEASER.search(flat):
        raise NoAd("a teaser: the text ends where the rest is a click away")
    got = signs(flat)
    if opened and (got or sum(ln.startswith(ats.AD_BULLET) for ln in lines) >= 3):
        return ats.Ad(flat, shaped)
    if len(got) < 2 or not got & {"duties", "needs"}:
        raise NoAd("nothing under the title reads as a job ad")
    return ats.Ad(flat, shaped)


# --- a posting's own page ----------------------------------------------------

def posting_ad(page: str, title: str, others=(), url: str = "") -> "ats.Ad":
    """The ad on a page that is one posting's own, or NoAd, NotThisPosting or
    Closed. `others` are the company's other open titles (the list test);
    `url` is the page's address, whose last part may be what says it is this
    posting where the page has no <h1> at all (a design tool's)."""
    title = ats.plain(str(title or ""))
    root = tree(page)
    said = _doc_title(page)
    found = _title_nodes(root, title)
    if len(found) > MAX_SAID:
        raise NotThisPosting(f"the title stands on {len(found)} lines of the page")
    found = [n for n in found if not _is_theirs(words(n), title, others)]
    heads = [n for n in found if n.tag == "h1" or any(k.tag == "h1" for k in _up(n))]
    if not heads and (_says(title, said) or same_title(title, said)):
        heads = found
    if not heads and len(found) == 1 and not any(n.tag == "h1" for n in _walk(root)):
        slug = urllib.parse.unquote(urllib.parse.urlsplit(url or "").path).rstrip("/").rsplit("/", 1)[-1]
        if _says(words(found[0]), slug):
            heads = found
    if heads and not any(n.tag == "h1" or any(k.tag == "h1" for k in _up(n)) for n in heads) \
            and any(n.tag == "h1" and n.size <= 300 and same_title(title, words(n)) for n in _walk(root)):
        heads = []                       # the page's own <h1> is another of their open titles
    if not heads:
        if _MISSING.search(said):
            raise NoAd("an error or a sign-in page")
        raise NotThisPosting("no heading on the page is this posting's title")
    why: Exception | None = None
    keep = {id(m) for n in heads for m in [n, *_up(n)]}
    _prune(root, True, keep)
    if any((set(_tokens(words(h))) - set(_tokens(title))) & {"filled", "closed", "expired"} for h in heads):
        raise Closed("the heading says the posting has closed")
    for h in heads:
        try:
            return _ad_under(root, h, title, others)
        except (NoAd, NotThisPosting, Closed) as exc:
            why = why or exc
    raise why


_PAYLOCITY_BOARD = re.compile(r"/recruiting/jobs/(?:all|list)/([^/?#]+)", re.I)


def paylocity_ad(page: str, ref: str) -> "ats.Ad":
    """The ad on a Paylocity job's own page (/Recruiting/Jobs/Details/<JobId>).

    A data block repeats the ad on some pages only (72 of 120), so it is not
    asked: the ad is the boxes under .job-preview-details,
    each headed by a .job-listing-header (Job Type, Description, Requirements,
    ...), between two Apply buttons. All of it is taken and nothing else.

    WHOSE JOB IT IS IS READ OFF THE PAGE: it links its own board, and a page
    whose board is not `ref`'s is another company's job."""
    root = tree(page)
    has = lambda n, c: c in (n.attrs.get("class") or "").split()            # noqa: E731
    want = _PAYLOCITY_BOARD.search(ref or "")
    boards = {m.group(1).casefold() for n in _walk(root) if n.tag == "a"
              for m in [_PAYLOCITY_BOARD.search(n.attrs.get("href") or "")] if m}
    if not want or want.group(1).casefold() not in boards:
        raise NotThisPosting("the page does not link this company's own board")
    box = [n for n in _walk(root) if has(n, "job-preview-details")]
    if len(box) != 1:
        raise NoAd(f"{len(box)} job boxes on the page")
    heads = set()
    for n in list(_walk(box[0])):
        if has(n, "job-listing-header"):
            n.tag = "h3"
            heads.add(" ".join(words(n).split()).casefold())
        n.kids = [k for k in n.kids if isinstance(k, str)
                  or not ({"apply-link-marker", "icon-return", "custom-link-color"}
                          & set((k.attrs.get("class") or "").split())
                          or (k.tag == "a" and _PAYLOCITY_BOARD.search(k.attrs.get("href") or "")))]
    lines = _lines_of(_markup(box[0], box[0].at, box[0].end))
    # a box the employer left empty: the vendor's own header, never the ad's last
    # line, which is a heading here too where the employer set it in bold
    while lines and (not lines[-1].strip() or (
            lines[-1].startswith(ats.AD_HEADING)
            and " ".join(lines[-1][len(ats.AD_HEADING):].split()).casefold() in heads)):
        lines.pop()
    shaped = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    flat = "\n".join(b for b in (_bare(x) for x in lines) if b)
    if len(flat) < MIN_SHORT:
        raise NoAd(f"{len(flat)} characters in the job's box")
    if says_closed(flat[:600]) and len(flat) < 4000:
        raise Closed("the page says the posting has closed")
    return ats.Ad(flat, shaped)


def _up(n: Node) -> list[Node]:
    out = []
    while n.up is not None:
        n = n.up
        out.append(n)
    return out


def _ad_under(root: Node, h: Node, title: str, others) -> "ats.Ad":
    """The ad that starts after heading `h`: up to the end of the smallest
    container that holds both the title and the last block that reads as ad.

    WHAT STANDS RIGHT BEFORE THE HEADING IS READ TOO, for one thing: a notice
    that the posting has closed. Many sites print it as a banner above the
    title, and 13 wordings of 13 tried there were filed as an open job's ad
    (blind review, 2026-12-24). And what stands right after the container, for
    the link of a teaser."""
    above = [b for b in (_bare(x) for x in _lines_of(_markup(root, root.at, h.at))) if b]
    if _notice(above[-6:]):
        raise Closed("the page says, above the title, that the posting has closed")
    last = None
    for n in _walk(root):
        if n.at < h.end or n.tag not in _BLOCKS or n.tag in ("br", "hr"):
            continue
        own = "".join(k if isinstance(k, str) else words(k) if k.tag not in _BLOCKS else " " for k in n.kids)
        own = re.sub(r"\s+", " ", own).strip()
        if not own:
            continue
        if _STOP.match(own) and last is not None and n.tag in _HEADS:
            break                        # ("More open positions": what follows is theirs)
        if signs(own):
            last = n
    if last is None:
        rest = " ".join(words(n) for n in _walk(root) if n.at >= h.end and n.tag in ("p", "h2", "h3", "h4", "div"))
        if says_closed(rest[:600]):
            raise Closed("the page says the posting has closed")
        raise NoAd("nothing under the title reads as a job ad")
    box = next(u for u in _up(h) if u.at <= last.at and last.end <= u.end)
    under = next((b for b in (_bare(x) for x in _lines_of(_markup(root, box.end, root.end))) if b), "")
    if _MORE.match(under):
        raise NoAd("a teaser: the text ends where the rest is a click away")
    return _judge(_tidy(_lines_of(_markup(box, h.end, box.end)), title), title, others)


# --- a careers page that prints every ad on itself ---------------------------

def _mark(n: Node) -> tuple:
    """What a line looks like to the page: its tag and its classes."""
    return n.tag, " ".join(sorted((n.attrs.get("class") or "").split()))


def sections(page: str, titles) -> dict:
    """{title: Ad} for each of `titles` whose own ad the page prints under it.
    A title with no answer is simply absent: the caller says "not read".

    WHERE ONE JOB'S TEXT ENDS IS NEVER GUESSED. Two layouts are read:

      BOXED (_boxed): an accordion, a tab, a pop-up. The ad is what stands
      after the title inside the largest container holding no other line drawn
      as this title is drawn, and no other title of ours. The page's own markup
      is the boundary.

      ONE UNDER ANOTHER (_flowing): headings and paragraphs in one column. The
      ad runs to the next heading drawn the same way that is another of our
      titles. A heading in between that is neither a title of ours nor one of
      the ad's own ("Key responsibilities", or words the page repeats job after
      job) may be a job we do not list, and then nothing is filed: its text
      would be read as this one's.

    Only the title word for word (or, where no line is, the one line that
    carries it with a place added). TWO TITLES WITH ONE TEXT ARE BOTH REFUSED;
    so is one title with two different ads.
    """
    titles = list(dict.fromkeys(ats.plain(str(t or "")) for t in titles if t))
    root = tree(page)
    at: dict[str, list[Node]] = {}
    for t in titles:
        found = _title_nodes(root, t)
        exact = [n for n in found if _tokens(words(n)) == _tokens(t)]
        near = [n for n in found if not _is_theirs(words(n), t, titles)]
        at[t] = exact if 0 < len(exact) <= MAX_SAID else near if not exact and len(near) == 1 else []
    keep = {id(m) for ns in at.values() for n in ns for m in [n, *_up(n)]}
    _prune(root, False, keep)
    seen = list(_walk(root))
    said = {id(n): words(n) for ns in at.values() for n in ns}
    looks: dict[tuple, list[Node]] = {}
    wanted = {_mark(n) for ns in at.values() for n in ns}
    for n in seen:
        if _mark(n) in wanted and words(n):
            looks.setdefault(_mark(n), []).append(n)
    whose = {n.at: t for t, ns in at.items() for n in ns}
    got: dict[str, list] = {}
    for t in titles:
        for n in at[t]:
            peers = looks.get(_mark(n), [])
            for how in (_boxed, _flowing):
                span = how(root, n, t, peers, whose)
                if span is None:
                    continue
                box, end = span
                raw = _lines_of(_markup(box, n.end, end))
                try:
                    ad = _judge(_tidy(raw, t), t, [o for o in titles if o != t],
                                how is _boxed and _opens(box, n) and not any(_MORE.match(_bare(x)) for x in raw))
                except (NoAd, NotThisPosting, Closed):
                    continue
                got.setdefault(t, []).append(ad)
                break
    one = {t: ads[0] for t, ads in got.items() if len({str(a) for a in ads}) == 1}
    texts = [str(a) for a in one.values()]
    return {t: a for t, a in one.items() if texts.count(str(a)) == 1}


def _boxed(root: Node, n: Node, t: str, peers: list, whose: dict):
    """(container, its end) of the largest one round `n` that holds no other
    line drawn like it and no other title of ours; None where `n` stands alone
    on the page (nothing then says that the container is a job's)."""
    if len(peers) < 2 and len(set(whose.values())) < 2:
        return None
    other = [m.at for m in peers if m is not n] + [a for a, o in whose.items() if o != t]
    box = None
    for u in _up(n):
        if any(u.at <= a < u.end for a in other):
            break
        box = u
    return None if box is None else (box, box.end)


# a box that opens: <details>, or a class or id that says so as a whole word
_OPENS = re.compile(r"(?<![a-z])(?:modal|accordion|collapse|collapsible|pop-?up|dialog|toggle|tab-?(?:pane|panel|content)|"
                    r"drawer|expander?|lightbox)(?![a-z])", re.I)


def _opens(box: Node, n: Node) -> bool:
    """Is this box, or one inside it round the title or after it, something a
    person opens to read the whole of?"""
    for u in _walk(box):
        if u.tag == "details" or _OPENS.search(re.sub(r"([a-z])([A-Z])", r"\1-\2",
                                                      f"{u.attrs.get('class', '')} {u.attrs.get('id', '')}")):
            return True
    return False


def _flowing(root: Node, n: Node, t: str, peers: list, whose: dict):
    """(the column, where the next job starts), or None where that cannot be
    told (sections)."""
    mine = [m for m in peers if m.at in whose]
    if n.tag not in _HEADS or len({whose[m.at] for m in mine}) < 2:
        return None
    times: dict[tuple, int] = {}
    for m in peers:
        k = tuple(_tokens(words(m)))
        times[k] = times.get(k, 0) + 1
    after = [m for m in peers if m.at > n.at]
    end = None
    for m in after:
        if m.at in whose:
            if whose[m.at] == t:
                return None
            end = m.at
            break
        k = tuple(_tokens(words(m)))
        if times[k] < 2 and not signs(words(m)):
            return None                  # a heading that may be a job we do not list
    if end is None:
        return None                      # the last job of the column: nothing says where it ends
    first = min(m.at for m in mine)
    last = max(m.at for m in mine)
    box = next(u for u in _up(n) if u.at <= first and last < u.end)
    return box, end
