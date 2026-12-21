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
// The name before 2026-09-02 (data/brand.json old_domain). Every request on
// it, or on its www, is sent to SITE with the same path and query
// (functions/_middleware.js movedHost), so a link in an alert mailed
// before the move still opens.
export const OLD_DOMAIN = "solesourcejobs.com";
export const NAME = "SLED JOBS";
export const FROM = "SLED JOBS <alerts@sledjobs.com>";
// The one-line description of the site (data/brand.json "what"; its
// _what_comment says why it never promises every role).
export const WHAT = "Open roles at technology companies that serve state and local government and education.";
// Where an email loads its images while the site is signed-in only; see
// data/brand.json _public_assets_comment.
export const PUBLIC_ASSETS = "https://raw.githubusercontent.com/westjw/govtech-dock/main";
