#!/usr/bin/env python3
"""Who runs the site, the four policy pages, and the footer that names them.

THE OWNER'S "DO 3 FO SHO" (2026-11-24), item 3 of the 2026-11-22 legal
check: Privacy, Terms, Copyright and Accessibility pages anyone can read
without signing in, and a footer on every page naming who runs the site and
how to reach him. California's and Delaware's privacy laws want the policy
linked from the first page with the word "Privacy"; Google wants it for
"Continue with Google" and for Job Hunter's sign-in; Resend wants a name and
a postal address in every alert email.

ONE FOOTER, TWO LANGUAGES. The Functions draw the sign-in pages and the
gate's card, so functions/_footer.js restates footer_html() in JavaScript,
and selftest::check_every_page_names_who_runs_it holds the two to the same
bytes - the pattern functions/_brand.js and the mail shell already follow.

THE OPERATOR'S FACTS ARE NOT HERE. They live in functions/_brand.js and
reach this module through brand.py; they are placeholders until the owner
fills them in, and fill() writes whatever is there. What refuses a
placeholder is build_site.placeholder_refusal(), before anything is built,
so a page never says nothing, never guesses, and never ships a placeholder.
"""
from __future__ import annotations

import html as _html
import pathlib

import brand

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The four pages, in the order the footer names them: published path, the
# word on the link, and the source file at the repository root.
PAGES = [
    ("/privacy", "Privacy", "privacy.html"),
    ("/terms", "Terms", "terms.html"),
    ("/copyright", "Copyright", "copyright.html"),
    ("/accessibility", "Accessibility", "accessibility.html"),
]

# Where a page asks for the footer. Shipped pages carry this comment and
# fill() puts the footer in its place, so the footer is written once.
MARK = "<!--site-footer-->"


def footer_html() -> str:
    """The footer every page wears: who runs the site, where to write, and
    the four pages. Colours are inherited, so it reads on the board's ground,
    the landing page's dark band and the sign-in card alike; links are
    underlined so they never depend on colour alone."""
    e = _html.escape
    links = " &middot; ".join(
        f'<a href="{p}" style="color:inherit;text-decoration:underline;text-underline-offset:2px">{w}</a>'
        for p, w, _f in PAGES)
    return (
        '<footer class="sitefoot" style="max-width:1180px;margin:0 auto;padding:20px 24px 28px;'
        'font-size:13px;line-height:1.6;opacity:.92">'
        f'<p style="margin:0">{e(brand.NAME)} is run by {e(brand.OPERATOR)}, '
        f'{e(brand.POSTAL)}. Write to '
        f'<a href="mailto:{e(brand.CONTACT)}" style="color:inherit;text-decoration:underline;'
        f'text-underline-offset:2px">{e(brand.CONTACT)}</a>.</p>'
        f'<nav aria-label="Site policies" style="margin-top:6px">{links}</nav>'
        '</footer>')


def fill(text: str) -> str:
    """A page's tokens with the operator's facts, and its footer mark with
    the footer. The tokens are the only braces a page may carry for this."""
    return (text.replace(MARK, footer_html())
            .replace("{{OPERATOR}}", _html.escape(brand.OPERATOR))
            .replace("{{POSTAL}}", _html.escape(brand.POSTAL))
            .replace("{{PHONE}}", _html.escape(brand.PHONE))
            .replace("{{EFFECTIVE}}", _html.escape(brand.EFFECTIVE))
            .replace("{{DOMAIN}}", _html.escape(brand.DOMAIN))
            .replace("{{CONTACT}}", _html.escape(brand.CONTACT))
            .replace("{{NAME}}", _html.escape(brand.NAME)))


def mail_footer_html(why: str) -> str:
    """The lines every email ends with, under its own links (the unsubscribe,
    where it has one): why this person gets it, then who sends it, the postal
    address, where to write and where the policy is. functions/_footer.js
    mailFooterHTML() is the same, and the selftest holds them together."""
    e = _html.escape
    return ((f'{e(why)}<br>' if why else "")
            + f'{e(brand.NAME)} is run by {e(brand.OPERATOR)}, {e(brand.POSTAL)}. '
            f'Questions: <a href="mailto:{e(brand.CONTACT)}" style="color:#0B57C4">'
            f'{e(brand.CONTACT)}</a>. '
            f'<a href="{brand.SITE}/privacy" style="color:#0B57C4">Privacy</a>')


def mail_footer_text(why: str) -> str:
    """The same lines for the plain-text part."""
    return "\n".join(x for x in (
        why,
        f"{brand.NAME} is run by {brand.OPERATOR}, {brand.POSTAL}.",
        f"Questions: {brand.CONTACT}. Privacy: {brand.SITE}/privacy") if x)
