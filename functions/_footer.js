/* THE FOOTER EVERY PAGE WEARS, for the pages the Functions draw (the
 * sign-in pages and the gate's card), and the lines every email ends with.
 *
 * scripts/legal.py footer_html() writes the same footer into every page the
 * build ships. A Function cannot import Python, so it is restated here, and
 * selftest::check_every_page_names_who_runs_it holds the two to the same
 * bytes: change one and that check names the other. Who runs the site is
 * read from ./_brand.js, the one place it is written (placeholders until the
 * owner fills them in; the selftest refuses a build that would print one).
 */
import { NAME, SITE, OPERATOR, POSTAL, CONTACT } from "./_brand.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" }[c]));

export const PAGES = [
  ["/privacy", "Privacy"],
  ["/terms", "Terms"],
  ["/copyright", "Copyright"],
  ["/accessibility", "Accessibility"],
];

const LINK = "color:inherit;text-decoration:underline;text-underline-offset:2px";

export function footerHTML() {
  const links = PAGES.map(([p, w]) => `<a href="${p}" style="${LINK}">${w}</a>`).join(" &middot; ");
  return '<footer class="sitefoot" style="max-width:1180px;margin:0 auto;padding:20px 24px 28px;'
    + 'font-size:13px;line-height:1.6;opacity:.92">'
    + `<p style="margin:0">${esc(NAME)} is run by ${esc(OPERATOR)}, ${esc(POSTAL)}. Write to `
    + `<a href="mailto:${esc(CONTACT)}" style="${LINK}">${esc(CONTACT)}</a>.</p>`
    + `<nav aria-label="Site policies" style="margin-top:6px">${links}</nav>`
    + "</footer>";
}

/* An email's last lines, under its own links (the unsubscribe, where it has
 * one): why this person gets it, then who sends it, the postal address, where
 * to write and where the policy is. */
export function mailFooterHTML(why) {
  return (why ? `${esc(why)}<br>` : "")
    + `${esc(NAME)} is run by ${esc(OPERATOR)}, ${esc(POSTAL)}. `
    + `Questions: <a href="mailto:${esc(CONTACT)}" style="color:#0B57C4">${esc(CONTACT)}</a>. `
    + `<a href="${SITE}/privacy" style="color:#0B57C4">Privacy</a>`;
}

export function mailFooterText(why) {
  return [why, `${NAME} is run by ${OPERATOR}, ${POSTAL}.`,
          `Questions: ${CONTACT}. Privacy: ${SITE}/privacy`].filter(Boolean).join("\n");
}
