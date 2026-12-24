#!/usr/bin/env python3
"""The contact details in a job ad's prose: where each address and number is.

THE ROLE PAGE SAYS "with any contact address or phone number taken out", and
the ad's text is committed to a public repository, whose history keeps it. The
review of 2026-12-24 read the first 1,526 ads and found that sentence false: a
named recruiter's eight-digit Norwegian number stood after "Telefon:", because
the only shapes looked for were ten digits 3-3-4 and a leading "+". Spelled-out
addresses ("name (at) host dot com") passed too.

WHY THIS IS NOT IN privacy.py. privacy.PHONE and phone_in screen NAMES (an
exhibitor list, a conference, a headline): there a false hit throws a company
away, there are no words around the number to read, and the selftest holds them
equal to review_roles' copy. An ad is prose, so a number is judged by the words
and figures beside it. jd_store is the one caller. privacy still says what an
address is (is_address: a placeholder or a machine is nobody's).

HOW A NUMBER IS JUDGED. Every run of digits is a candidate, less what is
plainly something else: money, a date, a span of years, a ZIP+4, a standard or
a requisition, RFP or article number named as one just before it. Then it goes
if any of these holds:
  1. its own shape says so with no words at all: ten digits 3-3-4, a "+" or
     "00" country code, a leading 0 in groups (UK, DE, FR, NL, SE, AU, RO), the
     Nordic pairs (12 34 56 78) and 3-2-3, a US number with letters;
  2. a word for a telephone stands before it ("tlf.", "puh.", "Teléfono") or in
     brackets after it, in any of the thirteen languages the board carries;
  3. a word for getting in touch does ("call", "ring", "kontakt"), or an address
     just taken out stands beside it, and the words between lead to a number.
A count written in thousands ("1 500 000 residents") needs 2, or 3 ending its
line, because a Spanish or Polish mobile is written exactly the same way.

WHAT IS NOT FOUND, said plainly: eight or nine undivided digits with no word
for a telephone, an address or a contact beside them, and a number in words.
suspects() is the second look, wider and written apart from the first: what it
names is not stored at all (jd_store.refusal).
"""
from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import privacy                                              # noqa: E402

NUMBER_REMOVED = "[number removed]"

# ---------------------------------------------------------------- addresses
#
# The @ as it is typed, spaced, bracketed, escaped or said; the dot likewise.
_OPEN, _SHUT = r"[(\[{<]", r"[)\]}>]"
_AT_SIGN = r"[ ]?(?:@|%40|&#0*64;|&#x40;|&commat;)\n?[ ]?"
_AT_BRACKET = rf"[ ]?{_OPEN}[ ]?(?:at|@|\u00e4t|arroba|chiocciola|snabel-?a|malpa|ma\u0142pa)[ ]?{_SHUT}[ ]?"
_AT_SAID = r"(?:[ ]at[ ]|_at_)"
_DOT_BRACKET = rf"[ ]?{_OPEN}[ ]?(?:dot|\.|punkt|punto|ponto|point|punct|kropka|piste|prik)[ ]?{_SHUT}[ ]?"
_DOT_SAID = r"(?:[ ](?:dot|punkt|punto|ponto|kropka|piste|prik)[ ]|_dot_)"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
# (from the word's own beginning: a pattern free to start inside a word is
# quadratic in a long one, and one malformed field would cost the night minutes)
_NAME_CHAR = r"[^\s@<>()\[\]{},;:\"'|\\/?=&#!*]"
_NAME = rf"(?<!{_NAME_CHAR}){_NAME_CHAR}+"
# Where the dot is loose ("host .com", "host. com") the ending must be one
# people use and not also a word, or "find us @ Acme. In 2025" is an address.
_ENDING = (r"(?:com|org|net|gov|edu|info|biz|io|ai|co|app|dev|tech|eu|us|uk|ca|au|nz|dk|se|fi|fr|nl|pt|ro|pl|ch|"
           r"mx|br|ie|cz|cloud|agency|jobs)")
_DOMAIN_TIGHT = rf"{_LABEL}(?:\.{_LABEL})*\.[A-Za-z]{{2,}}"
_DOMAIN_LOOSE = rf"{_LABEL}(?:\.{_LABEL})*(?:[ ]\.[ ]?|\.[ ]){_ENDING}(?:\.[a-z]{{2}})?(?![\w\-])"
_DOMAIN_SAID = rf"{_LABEL}(?:(?:\.|{_DOT_BRACKET}|{_DOT_SAID}){_LABEL})*(?:{_DOT_BRACKET}|{_DOT_SAID})[A-Za-z]{{2,}}"
# said with a plain "at", the ending must be one too: "at noon dot the i"
_DOMAIN_PLAIN = rf"{_LABEL}(?:(?:\.|{_DOT_BRACKET}|{_DOT_SAID}){_LABEL})*(?:{_DOT_BRACKET}|{_DOT_SAID}){_ENDING}"
_WRITTEN = re.compile(
    rf"({_NAME})(?:"
    rf"(?:{_AT_SIGN}|{_AT_BRACKET})(?P<a>{_DOMAIN_SAID}|{_DOMAIN_LOOSE}|{_DOMAIN_TIGHT})"
    rf"|{_AT_SAID}(?P<b>{_DOMAIN_PLAIN})(?![\w\-]))", re.I)
# "E-mail: jane at host.com": only a label with its colon makes "at" an @;
# "apply at host.com" names a website.
_LABELLED = re.compile(
    rf"(?:e-?mail|e-?post|s\u00e4hk\u00f6posti|courriel|correo|mejl)[ ]?:[ ]?({_NAME})[ ]at[ ](?P<a>{_DOMAIN_TIGHT})", re.I)
# Nothing above can match a text with none of these: most ads have none
_HINT = re.compile(rf"@|%40|&#|&commat|[ _]dot[ _]|{_AT_BRACKET}|:[ ]?\S+[ ]at[ ]", re.I)
# A word before a spaced @ that is no mailbox: "from @acme.com", "an @acme.com
# address". Fraud notices write these (80 in the 1,685 ads), and they name the
# employer's domain, nobody's address.
_NOT_A_NAME = set((
    "a an the from use uses using used only not no with to via at or and by of in on is are our your their its us "
    "me you any all email emails e-mail e-mails mail address addresses ending ends end official domain domains visit "
    "follow see like as than for valid have has containing contain contains includes including through between "
    "symbol fra fr\u00e5n von de del di da van od din z et und og och ja").split())


def _is_somebodys(name: str, domain: str) -> bool:
    d = re.sub(rf"{_DOT_BRACKET}|{_DOT_SAID}", ".", domain, flags=re.I)
    d = re.sub(r"\s", "", d).rstrip(".").lower()
    # (privacy knows a no-reply sender by its name; an accented one it cannot read)
    whose = name if re.fullmatch(r"[A-Za-z0-9._%+\-]+", name) else "x"
    return bool(re.search(r"\w", name)) and privacy.is_address(f"{whose}@{d}")


def scrub_addresses(t: str) -> str:
    """`t` with every address that is somebody's replaced, however written."""
    def out(m: re.Match) -> str:
        name = m.group(1)
        domain = next(g for g in m.groupdict().values() if g)
        between = m.group(0)[len(name):len(name) + 2]
        if between[:1] != "@" and name.strip(".-").lower() in _NOT_A_NAME:
            return m.group(0)
        if not _is_somebodys(name, domain):
            return m.group(0)
        return privacy.REDACTED
    if not _HINT.search(t):
        return t
    t = _LABELLED.sub(lambda m: m.group(0)[:m.start(1) - m.start()] + privacy.REDACTED
                      if m.group(1).lower() not in _NOT_A_NAME and _is_somebodys(m.group(1), m.group("a"))
                      else m.group(0), t)
    return privacy.redact(_WRITTEN.sub(out, t))


# ------------------------------------------------------------------ numbers
#
# A run of digits with what people put between them. A comma is not in it: no
# country writes one inside a phone number and every salary has one.
_DASH = r"\-\u2012\u2013\u2014\u2212"
_SEP = rf"(?:\u00b7|(?:[ ]?[.{_DASH}/()]){{0,3}}[ ]?)"
_RUN = re.compile(rf"(?<!\d)(?<!\d[.,])\+?[ ]?\(?\+?\d(?:{_SEP}\d){{5,}}(?!\d)")
# six digits with nothing but punctuation between: under that there is no number
_FEW = re.compile(r"\d(?:[^\w,]{0,6}\d){5}")
_CURRENCY = (r"(?:USD|CAD|AUD|NZD|EUR|GBP|DKK|NOK|SEK|CHF|PLN|RON|MXN|BRL|INR|SGD|kr\.?|z\u0142|lei|"
             r"[$\u20ac\u00a3\u00a5\u20b9])")
_AMOUNT = rf"\d{{1,3}}(?:[ ,.'\u2019]\d{{3}}(?!\d|[{_DASH}]\d{{4}}))+(?:[.,]\d{{1,2}})?(?!\d)|\d+(?:[.,]\d{{1,3}})*"
_SPAN = rf"(?:[ ]?(?:[{_DASH}]|to|and|til|till|bis|\u00e0|a|do)[ ]?)"
_DAY, _MONTH, _YEAR = r"(?:3[01]|[12]\d|0?[1-9])", r"(?:1[0-2]|0?[1-9])", r"(?:19|20)\d\d"
_YEARS = re.compile(rf"(?<!\d){_YEAR}(?:[ ]?[{_DASH}/ ][ ]?{_YEAR})+(?!\d)")
_ZIP4 = re.compile(r"(?<![\d)][ \-])(?<![\d)])\d{5}-\d{4}(?!\d)")
_ELSE = [re.compile(p, re.I) for p in (
    # money, before or after its sign
    rf"{_CURRENCY}[ ]?(?:{_AMOUNT})(?:[ ]?[km]\b)?(?:{_SPAN}{_CURRENCY}?[ ]?(?:{_AMOUNT}))?",
    rf"(?<![\d.,])(?:{_AMOUNT})(?:{_SPAN}(?:{_AMOUNT}))?[ ]?{_CURRENCY}(?!\w)",
    # a day, a month of a year, a day written year first
    rf"(?<!\d){_DAY}(?P<s>[./{_DASH}]){_MONTH}(?P=s){_YEAR}(?!\d)",
    rf"(?<!\d){_MONTH}(?P<u>[./{_DASH}]){_DAY}(?P=u){_YEAR}(?!\d)",
    rf"(?<!\d){_YEAR}[./{_DASH}]{_MONTH}[./{_DASH}]{_DAY}(?!\d)",
    rf"(?<!\d){_MONTH}[./]{_YEAR}(?!\d)",
    # a row of ZIP codes that begin with 0; round the clock
    r"(?<!\d)24[ ]?[x/][ ]?7(?:[ ]?[x/ ][ ]?365)?(?!\d)", r"(?<!\d)0\d{4}(?:[ /]0\d{4})+(?!\d)",
    # hours: 08.00-16.30
    rf"(?<!\d)[0-2]\d\.[0-5]\d[ ]?[{_DASH}][ ]?[0-2]\d\.[0-5]\d(?!\d)",
    # a figure with thousands commas, whole
    r"(?<!\d)\d{1,3}(?:,\d{3})+(?:\.\d+)?")]
# NAMED AS SOMETHING ELSE, in the words just before it
_REF = re.compile(
    r"(?:\b(?:req(?:uisition)?|ref(?:erence|erens|eranse|erenz)?|rfp|rfq|rfi|rfx|itb|ifb|bid|tender|solicitation|contract|id|iso|"
    r"iec|nist|sp|fips|en|ansi|zip|ein|fein|duns|uei|naics|cage|case|ticket|article|artikel|art|version|cvr|kvk|siret|"
    r"siren|nip|cui|org|stellen-?id|kennziffer|kennz|jr|job|position|posting|vacancy|opening|code|grant|permit|"
    r"licen[sc]e|patent|po|sku|serial|account|invoice|section|sec|statute|chapter|title|cfr|usc|page|item|part)\b"
    r"[\s.:#\-]*(?:(?:id|ids|no|nos|nr|num|number|numbers|nummer|numero|num\u00e9ro|n\u00famero|code|job|posting|req|"
    r"requisition)\b[\s.:#\-]*){0,3}|#[ ]?)[\w]{0,4}[\-_]?$", re.I)
# A WORD FOR A TELEPHONE: en, da, nb, sv, fi, de, fr, nl, es, pt, ro, it, pl
_TEL = (r"(?:\w*t[e\u00e9]l[e\u00e9](?:ph|f)[o\u00f3]+n(?!y|ie\b|ia\b)\w*|t[e\u00e9]l(?=[\s.:/(\d+]|$)|"
        r"(?:cell|smart|mobile|work|home|office)?[ ]?phone(?:s(?=:))?|ph(?=[.:#])|tlf|tfn|tfno|telf|tlfn|tlm|"
        r"(?:tele)?fax|puh(?:elin\w*)?|gsm|matkapuh\w*|handy(?:nummer)?|mobiln\w+|mobiltel\w*|whats[ ]?app|wa\.me|"
        r"hotline|helpline|infolinia|tty|tdd|voicemail|cellulare|cellphone|celular|telem[o\u00f3]vel|m[o\u00f3]vil|rufnummer|"
        r"durchwahl|festnetz|v\u00e4xel|toll[ -]?free|kom(?=\.)|kom[o\u00f3]rk\w*|sms|dial)")
_TEL_MARK = r"[\u260e\u260f\u2706\U0001f4de\U0001f4f1\U0001f4f2\U0001f57f]\ufe0f?"
_TEL_WORD = re.compile(rf"(?<![^\W\d_]){_TEL}(?![^\W\d_])|{_TEL_MARK}|(?:(?<=[\s|,(])|(?<![\s\S]))[TMCPF][ ]?:", re.I)
# A WORD FOR GETTING IN TOUCH, weaker: "call" is also what a call centre does
_TOUCH = re.compile(
    r"(?<!\w)(?:call|calling|ring|ringe|ringa|mobile|mobil|mobiel|mob|cell|cel|text|soita\w*|numero\w*|anruf\w*|anrufen|rufen|"
    r"appel\w*|joindre|contacter|portable|bel|bellen|llam\w+|ll\u00e1m\w+|ligue|ligar|suna\w*|sun\u0103|suna\u021bi|"
    r"apela\w*|chiam\w+|zadzwo\w+|dzwo\w+|contact\w*|kontakt\w*|contatt\w*|reach|reached|direct|direkte|n\u00e5s|"
    r"yhteytt\u00e4|sp\u00f8rgsm\u00e5l|sp\u00f8rsm\u00e5l|fr\u00e5gor|questions|fragen|vragen|pytania|recruiter|"
    r"rekrytering\w*|r\u00e5dgiver)(?!\w)", re.I)
# the words between a contact word and its number that lead to a number
_LEADS = re.compile(
    r"(?:^|\W)(?:is|er|ist|est|es|jest|este|at|on|via|p\u00e5|pa|under|unter|au|al|a|ao|la|op|pod|nr|no|number|nummer|num\u00e9ro|n\u00famero|"
    r"numero\w*|num\u0103r\w*|numer\w*|or|eller|oder|ou|of|o|sau|lub|and|og|och|und|et|y|e|us|me|him|her|now|today|"
    r"oss|meg|mig|call|ring|ringe|ringa|bel|text)[\s.:#(]*$|(?:[:,|(\u2022]|[ ][\-\u2013\u2014])\s*$|^[\s.:(\-]*$", re.I)
_GAP = 70
_SENTENCE = re.compile(r"\w{4,}[.!?;]\s")
_COUNT = re.compile(r"\+?[ ]?\d{1,3}(?:[ .]\d{3})+")        # 1 500 000, and a Polish mobile
_ENDS = re.compile(r"\s*(?:$|[\n.,;)|\]]|(?:or|eller|oder|ou|o|sau|lub|and|og|och|und|et|y|e|i)[ ])")
_AFTER = re.compile(rf"[ ]?\((?:{_TEL}|mobil\w*|cell|direct|office|work|direkte)[^\n)]{{0,20}}\)", re.I)
_EXTENSION = re.compile(
    re.escape(NUMBER_REMOVED) + r"[ ]?,?[ ]?\(?(?:ext(?:ension)?|x|poste|durchwahl|dw|anknytning|ankn|lokal|toestel|"
    r"tst|int|interno|ramal|wew|alanumero)(?![^\W\d_])[ ]?[.:#]?[ ]?\d{1,6}\)?(?!\d)", re.I)
# A US number with letters: "1-800-GOV-JOBS", "(602) 555-HELP". Capitals only,
# and the exchange cannot begin with 0 or 1, so "800-171 CMMC" is a standard.
_LETTERS = re.compile(
    r"(?<![\w\-])(?:\+?1[ .\-]8(?:00|33|44|55|66|77|88)[ .\-](?=[A-Z0-9\-]*[A-Z]{3})[A-Z0-9](?:-?[A-Z0-9]){6,9}"
    r"|(?:\+?1[ .\-])?\(?[2-9]\d\d\)?[ .\-][2-9]\d\d-[A-Z]{4})(?![\w\-])")

# SHAPES THAT ARE A NUMBER WITH NO WORD BESIDE THEM
_G = rf"(?:[ ]?[.{_DASH}/()\u00b7]){{0,2}}[ ]?"
_NANP = rf"\(?[2-9]\d\d\)?{_G}(?:[2-9]\d\d{_G}\d{{4}}|\d{{3}}{_G}(?!(?:19|20)\d\d)\d{{4}})"
_ALONE = [re.compile(p) for p in (
    rf"(?<!\d)(?<!\d[.,])(?:\+?1{_G})?{_NANP}(?!\d)",
    # a country code, any grouping: +45 12 34 56 78, +4791234567, +44 (0)20 7946 0958
    rf"(?<!\d)\(?\+[ ]?\(?[1-9]\d{{0,2}}\)?(?:{_SEP}\d){{6,13}}(?!\d)",
    rf"(?<!\w)(?<!\d[.,])\(?00[1-9]\d{{0,2}}\)?[ .{_DASH}/](?:{_SEP}\d){{6,12}}(?!\d)",
    # a leading 0, in groups or ten and eleven digits running
    rf"(?<!\w)(?<!\d[.,])(?:\(0[1-9]\d{{0,4}}\)|0[1-9]\d{{0,4}})[ ]?[ .{_DASH}/]?[ ]?\d(?:{_SEP}\d){{4,9}}(?!\d)",
    # Nordic: four pairs, and the mobile's 3-2-3
    r"(?<!\w)(?<!\d[.,\-/ ])[2-9]\d(?:[ .]\d\d){3}(?![ .,]?\d)",
    r"(?<!\w)(?<!\d[.,\-/ ])[49]\d\d \d\d \d{3}(?![ .,]?\d)")]


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _hidden(t: str) -> str:
    """`t`, same length, with what is plainly something else blotted out."""
    def blot(m: re.Match) -> str:
        return "\x00" * len(m.group(0))
    for p in _ELSE:
        t = p.sub(blot, t)
    return _ZIP4.sub(blot, _YEARS.sub(blot, t))


def _a_series(run: str) -> bool:
    """"25 50 75 90", "01 02 03 04 05": steps, not a number anybody dials."""
    g = [int(x) for x in re.findall(r"\d+", run)]
    steps = {b - a for a, b in zip(g, g[1:])}
    return len(g) > 3 and (all(x % 5 == 0 for x in g) or (len(steps) == 1 and abs(steps.pop()) <= 10)) \
        or len(g) == 3 and all(x % 50 == 0 for x in g)      # 250/500/1000 users


def _round(run: str) -> bool:
    return bool(re.search(r"0{5}$", _digits(run)))          # +10 000 000 records


def _an_id(t: str, a: int, b: int) -> bool:
    """Ten digits running that sit in an address or a word (gh_jid=4512892009),
    or begin with 1, which no area code does."""
    run = t[a:b]
    return run.isdigit() and len(run) == 10 and (
        run[0] == "1" or bool(re.search(r"[\w=/%&_\-]$", t[:a][-1:])) or bool(re.match(r"[\w/?&_]", t[b:b + 1])))


def _spoken_for(before: str) -> bool:
    return bool(_REF.search(before[-60:]))


def _told(t: str, a: int, b: int) -> bool:
    """Do the words beside t[a:b] say it is a telephone number (2 and 3)?"""
    run, before, after = t[a:b], t[max(0, a - _GAP):a], t[b:b + 40]
    n = len(_digits(run))
    count = bool(_COUNT.fullmatch(run.strip()))
    if _AFTER.match(after):
        return True
    ends = bool(_ENDS.match(after)) and not _round(run)
    for word in reversed(list(_TEL_WORD.finditer(before))):
        gap = before[word.end():]
        if re.search(r"\d", gap) or _SENTENCE.search(gap) or _spoken_for(gap):
            break
        near = bool(_LEADS.search(gap))
        if near and (n >= 6) and (not count or ends or re.fullmatch(r"[\s.:]*", gap)):
            return True
        # "Telefon Per Hansen 912 34 567": only a name between
        if n >= 7 and "\n" not in gap and not count and all(w[:1].isupper() for w in re.findall(r"[^\W\d_]+", gap)):
            return True
        break
    if n < 7 or (count and not ends):
        return False
    for word in reversed(list(_TOUCH.finditer(before))):
        gap = before[word.end():]
        if re.search(r"\d|\n", gap) or _SENTENCE.search(gap) or _spoken_for(gap):
            break
        if _LEADS.search(gap):
            return True
        break
    # beside an address just taken out: a recruiter's signature
    here = before.rfind(privacy.REDACTED)
    if here >= 0:
        gap = before[here + len(privacy.REDACTED):]
        if not re.search(r"\d", gap) and not _spoken_for(gap) and (_LEADS.search(gap) or re.search(r"\n\s*$", gap)):
            return True
    then = after.find(privacy.REDACTED)
    return then >= 0 and not re.search(r"\d", after[:then]) and bool(re.search(r"(?:^|\n|[:,|])[ ]*$", before))


def numbers(t: str) -> list[tuple[int, int, str]]:
    """(start, end, which rule) of every telephone number in `t`, in order.

    Only the text around six digits running is read (two ads in three have
    none): every pattern here over the whole of every ad is 25 seconds a check."""
    found = [(m.start(), m.end(), "letters") for m in _LETTERS.finditer(t)]
    windows: list[list[int]] = []
    for m in _FEW.finditer(t):
        lo, hi = max(0, m.start() - 2 * _GAP), m.end() + 2 * _GAP
        while 0 < lo and not t[lo - 1].isspace() and m.start() - lo < 4 * _GAP:
            lo -= 1                                          # never from inside a word
        if windows and lo <= windows[-1][1]:
            windows[-1][1] = hi
        else:
            windows.append([lo, hi])
    for lo, hi in windows:
        found += [(a + lo, b + lo, kind) for a, b, kind in _numbers_in(t[lo:hi])]
    out: list[tuple[int, int, str]] = []
    for a, b, kind in sorted(found):
        if out and a < out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]), out[-1][2])
        else:
            out.append((a, b, kind))
    return out


def _numbers_in(t: str) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    # (a word for a telephone is asked first, of the text as it is: "Phone:
    # 2014 2034" is a Danish number, and two years anywhere else)
    for m in [*_YEARS.finditer(t), *_ZIP4.finditer(t)]:
        if re.search(rf"(?:{_TEL_WORD.pattern})[\s.:]*$", t[max(0, m.start() - 30):m.start()], re.I):
            found.append((m.start(), m.end(), "told"))
    h = _hidden(t)
    for p, kind in ((privacy.PHONE, "3-3-4"), (_ALONE[0], "3-3-4"), (_ALONE[1], "country code"),
                    (_ALONE[2], "country code"), (_ALONE[3], "leading 0"), (_ALONE[4], "pairs"), (_ALONE[5], "3-2-3"),
                    (privacy.INTL_PHONE, "country code")):
        for m in p.finditer(h):
            a, run = m.start() + len(m.group(0)) - len(m.group(0).lstrip()), m.group(0)
            n = len(_digits(run))
            if n < 8 or _round(run) or _spoken_for(h[max(0, a - 60):a]) or _a_series(run) \
                    or (kind == "leading 0" and n < 9) or _an_id(h, a, m.end()):
                continue
            found.append((a, m.end(), kind))
    for m in _RUN.finditer(h):
        a = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
        if _told(h, a, m.end()):
            found.append((a, m.end(), "told"))
    return found


def scrub_numbers(t: str) -> str:
    """`t` with every telephone number, and the extension after it, replaced."""
    for a, b, _kind in reversed(numbers(t)):
        # a bracket the number opened or closed goes with it, never half a pair
        run = t[a:b]
        if run.count("(") > run.count(")") and t[b:b + 1] == ")":
            b += 1
        elif run.count(")") > run.count("(") and t[a - 1:a] == "(":
            a -= 1
        t = t[:a] + NUMBER_REMOVED + t[b:]
    return _EXTENSION.sub(NUMBER_REMOVED, t)


# ---------------------------------------------------------- the second look
_ANY_RUN = re.compile(r"\d(?:[^\w\n,]{0,3}\d){6,}")
_NEAR_WORD = re.compile(rf"(?<![^\W\d_])(?:{_TEL})(?![^\W\d_])|{_TEL_MARK}|" + re.escape(privacy.REDACTED), re.I)
_ANY_AT = re.compile(r"(?<![\w.+\-])[\w.+\-]*\w\s?(?:@|%40)\s?[\w\-]+(?:\s?\.\s?[\w\-]+)*\s?\.\s?[a-z]{2,}")


def suspects(t: str) -> list[str]:
    """What still looks like a contact detail after the scrub, by kind and never
    quoted (these words reach a public log). Wider than the scrub and not built
    from its rules, so a hole in one is not a hole in both: seven digits or more,
    in any grouping, on one line with a word for a telephone or an address taken
    out, that nothing explains; and a name, an @ and a host with an ending."""
    out = []
    if not _HINT.search(t) and not _ANY_RUN.search(t):
        return out
    h = re.sub(rf"(?<!\d){_YEAR}(?!\d)", "\x00" * 4, _hidden(t))
    for m in _ANY_RUN.finditer(h):
        lo, hi = h.rfind("\n", 0, m.start()) + 1, h.find("\n", m.end())
        # (the words beside it only: a run of 60,000 digits is not read as a word)
        beside = h[max(lo, m.start() - 60):m.start()] + " 0 " + h[m.end():min(hi if hi >= 0 else len(h), m.end() + 30)]
        if _NEAR_WORD.search(beside) and not _spoken_for(h[max(lo, m.start() - 60):m.start()]) \
                and not _COUNT.fullmatch(m.group(0)) and not _a_series(m.group(0)):
            out.append("a number beside a word for a telephone")
    for m in _ANY_AT.finditer(t):
        name, _, domain = re.sub(r"%40", "@", m.group(0)).partition("@")
        if name.strip().lower() not in _NOT_A_NAME and _is_somebodys(name, re.sub(r"\s", "", domain)):
            out.append("a name, an @ and a host")
    return out


def carries(t: str) -> bool:
    """Is there a contact detail in `t`: anything the scrub would take out, or
    anything the second look names?"""
    return bool(numbers(t)) or scrub_addresses(t) != t or bool(suspects(t))
