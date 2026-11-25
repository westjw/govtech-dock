/* The JS half of data/brand.json.
 *
 * A Pages Function cannot read a file out of the repository at runtime, so the
 * few brand facts the endpoints need are restated here. That duplication is
 * the thing that will rot, so scripts/selftest.py fails the build if these
 * values drift from data/brand.json - the same guard the alerts vocabulary
 * already has, for the same reason: the failure would otherwise be silent.
 *
 * When the domain changes, edit data/brand.json AND this file, then point the
 * Cloudflare Pages custom domain at the new name. selftest will tell you if
 * you did only one of the first two.
 *
 * FROM MOVED TO sledjobs.com ON 2026-09-03, the day Resend verified it. It
 * was held on the old domain deliberately: sending from a domain Resend has
 * never seen fails silently, with this endpoint still answering 200, which is
 * the shape of failure this project spends most of its guards on. The three
 * records were checked live before the move - a DKIM key distinct from the old
 * domain's, an SPF include for amazonses.com, and an MX at
 * feedback-smtp.us-east-1, the same region the old domain sends from.
 *
 * ALERTS ALREADY MAILED carry solesourcejobs.com links and still resolve,
 * because that domain remains attached to this Pages project. They break the
 * day it is handed to the federal board, and one confirmation email has ever
 * been sent, so that blast radius is one address.
 */
export const SITE = "https://sledjobs.com";
export const DOMAIN = "sledjobs.com";
export const NAME = "SLED JOBS";
export const FROM = "SLED JOBS <alerts@sledjobs.com>";

/* WHO RUNS THE SITE, AND WHERE TO WRITE (owner, 2026-11-24: "I run it
 * personally"; a postal address, a P.O. box or a mailbox service, is coming).
 * Every page's footer, the Privacy, Terms, Copyright and Accessibility pages,
 * and every email print these. THIS IS THE ONE PLACE THEY ARE WRITTEN:
 * scripts/brand.py reads them out of this file for the Python half (the
 * site build, the digests), and functions/_footer.js for the Functions.
 *
 * OPERATOR and POSTAL ARE PLACEHOLDERS until the owner gives his exact legal
 * name and his postal address, and PHONE until he gives the number the
 * Copyright page prints for the copyright agent (17 U.S.C. 512(c)(2) asks
 * for the agent's name, address, phone and email; a forwarding number will
 * do). EFFECTIVE is the day the four policy pages go live, written as
 * "24 November 2026"; each page prints it as its effective date (CalOPPA
 * asks for one), so it is filled in with the others, on the day of the
 * publish, and a page never states a date on which it was not in effect.
 * When one page changes later, write that page's own new date in place of
 * its {{EFFECTIVE}} token, so the other three keep theirs.
 *
 * A placeholder is anything between [[ and ]] (scripts/brand.py PLACEHOLDER).
 * WHILE ANY OF THE FOUR IS ONE, scripts/build_site.py REFUSES TO BUILD: it
 * exits 1 before writing anything, as its sanity gate does, so the Cloudflare
 * Pages build fails and the previous deployment, Functions included, stays
 * up. Pages cannot wait for the selftest (.github/workflows/selftest.yml), so
 * the refusal has to live in the build itself. The selftest holds it too:
 * check_a_build_with_a_placeholder_never_ships, and
 * check_the_operator_is_named_before_anything_ships, which fails while any
 * is a placeholder or one reaches a page or an email. Fill them in here and
 * nowhere else (CLAUDE.md, "Who runs the site"). CONTACT is the site's own
 * address, forwarded by Cloudflare Email Routing once the owner sets it up. */
export const OPERATOR = "[[OPERATOR'S LEGAL NAME]]";
export const POSTAL = "[[OPERATOR'S POSTAL ADDRESS]]";
export const PHONE = "[[COPYRIGHT AGENT'S PHONE NUMBER]]";
export const EFFECTIVE = "[[THE DAY THE POLICY PAGES GO LIVE]]";
export const CONTACT = `contact@${DOMAIN}`;

// Where an email loads its images while the site is signed-in only; see
// data/brand.json _public_assets_comment.
export const PUBLIC_ASSETS = "https://raw.githubusercontent.com/westjw/govtech-dock/main";
