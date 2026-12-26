#!/usr/bin/env python3
"""Render the six share cards to assets/og/*.png. Run by hand, rarely.

    python3 scripts/make_og_cards.py

A link to this board unfurled as a naked url in Slack, LinkedIn and iMessage
because there was no og:image anywhere. These are that image, one per tab, so
a shared link arrives looking like something rather than like nothing.

WHY A BROWSER, AND WHY THAT IS NOT A NEW DEPENDENCY. Composing text over a
background needs a rasteriser, and this repo has no image library on purpose.
Playwright is already here for the same shape of job - a one-off tool whose
OUTPUT is committed, never something refresh.py or CI depends on. Same
sanctioned exception as discover_js.py, and the cards are checked in, so
nobody needs the browser installed to build or deploy the site.

Every colour comes from data/brand.json. Nothing here restates a hex.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "og"

# Title, then the line under it. The words are the ones the tab itself uses -
# a card that promises something the page does not say is a card that lies.
CARDS = {
    # ALL SLED ROLES, NOT SALES ONLY (2026-12-08). The board opens on every
    # SLED role now, and these two said "Every open sales role" and "Sales
    # jobs in govtech" - pixels no copy guard could read. rendered.json now
    # records the words drawn, and selftest.check_share_cards holds them to
    # this table and to the middleware's Jobs title.
    "home": ("Jobs at govtech companies",
             "open roles at technology companies that serve state and local government"),
    # The card is the preview a link renders in Slack and on a timeline, so it
    # is read by more people than the page it points at.
    #
    # NO COUNTS IN A PICTURE. Nothing redraws these nightly, so "151
    # companies" stood over a board of 187 two days later (launch audit 3,
    # 2026-10-09), on the preview of every role, state page and filtered
    # board. A number belongs in the page's text, which is rebuilt every night.
    "jobs": ("Jobs at govtech companies",
             "open roles at govtech companies, refreshed daily"),
    "companies": ("The govtech map",
                  "every one we can find selling into state and local government"),
    "conferences": ("Where they exhibit",
                    "the floors these companies stand on, with dates"),
    # keyed by the app's tab names, which the middleware turns into
    # /assets/og/<tab>.png (Market intel's card went with the tab, 2026-12-15)
    "alerts": ("The new roles, by email",
               "on the days you choose, above the threshold you set"),
}


# NOTHING THIRD-PARTY IS FETCHED TO DRAW A CARD (2026-12-25, the owner's
# "comply with cloudflare"). The card is our own markup, but it linked Google
# Fonts' stylesheet, so every redraw sent a browser of ours to
# fonts.googleapis.com and fonts.gstatic.com with no robots.txt asked. The
# link is gone: the face is Archivo where this machine has it installed, the
# system's sans-serif where it has not (a redraw on a machine without Archivo
# draws the cards in that face - install Archivo first to keep the look), and
# the mascot is inline. The browser asks nothing of anybody: its context
# aborts every request (main, NO_REQUESTS) and runs no service worker.
NO_REQUESTS = "**/*"


def card_html(title: str, sub: str, brand: dict, mascot_b64: str) -> str:
    p = brand["palette"]
    ink, ice, beak = p["penguin"]["hex"], p["ice"]["hex"], p["beak"]["hex"]
    badge = p["badge"]["hex"]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<style>
 *{{margin:0;padding:0;box-sizing:border-box}}
 body{{width:1200px;height:630px;background:{ink};color:{ice};
   font-family:Archivo,system-ui,sans-serif;display:flex;flex-direction:column;
   justify-content:space-between;padding:72px 76px;position:relative;overflow:hidden}}
 .beak{{position:absolute;left:0;top:0;width:100%;height:10px;background:{beak}}}
 h1{{font-size:76px;font-weight:800;letter-spacing:-.03em;line-height:1.02;
   max-width:15ch;text-wrap:balance}}
 p{{font-size:31px;color:#C9DCE8;margin-top:22px;max-width:26ch;line-height:1.32}}
 /* The footer is LEFT-ALIGNED, not space-between. Space-between put the
    domain under the mascot's feet, where it was unreadable - the card's one
    job is to say whose link this is and it was the one illegible thing on it. */
 .foot{{display:flex;align-items:baseline;gap:16px}}
 .name{{font-size:27px;font-weight:800;letter-spacing:.02em}}
 .dot{{color:{beak}}}
 .dom{{font-size:23px;color:#7C97AA}}
 img{{position:absolute;right:64px;bottom:96px;width:250px;opacity:.97}}
 .rule{{width:104px;height:7px;background:{badge};margin:34px 0 0}}
</style></head><body>
<div class="beak"></div>
<div><h1>{title}</h1><p>{sub}</p><div class="rule"></div></div>
<img src="data:image/svg+xml;base64,{mascot_b64}" alt="">
<div class="foot">
  <div class="name">{brand['name']}</div>
  <span class="dot">&middot;</span>
  <div class="dom">{brand['domain']}</div>
</div>
</body></html>"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("needs playwright: pip install playwright && "
              "python -m playwright install chromium", file=sys.stderr)
        return 1

    brand = json.loads((ROOT / "data" / "brand.json").read_text())
    board = json.loads((ROOT / "data" / "board.json").read_text())
    orgs = f"{len(board.get('organizations', [])):,}"
    # Companies with at least one open role of any kind - the population the
    # jobs card describes since the board opened on every SLED role.
    hiring = f"{sum(1 for o in board.get('organizations', []) if o.get('open_roles')):,}"
    mascot = (ROOT / "assets" / "mascot" / "svg" / "mascot-stand.svg")
    if not mascot.exists():
        mascot = ROOT / "assets" / "mascot" / "svg" / "head-on-the-hunt.svg"
    b64 = base64.b64encode(mascot.read_bytes()).decode()

    OUT.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_fetch            # browser_env: no secret in a browser's environment
    with sync_playwright() as pw:
        # no secret in its environment, and no site it could reach itself
        # (render_fetch.launch_args), as every browser here is launched
        br = pw.chromium.launch(env=render_fetch.browser_env(), args=render_fetch.launch_args())
        # one honest identity, though it asks nothing of anybody (NO_REQUESTS)
        ctx = br.new_context(user_agent=render_fetch.UA, service_workers="block",
                             viewport={"width": 1200, "height": 630},
                             device_scale_factor=1)
        ctx.route(NO_REQUESTS, lambda route: route.abort("blockedbyclient"))
        render_fetch.no_sockets(ctx)
        page = ctx.new_page()
        for name, (title, sub) in CARDS.items():
            page.set_content(card_html(title, sub.format(orgs=orgs, hiring=hiring), brand, b64))
            page.wait_for_timeout(650)           # the layout and the inline mascot
            page.screenshot(path=str(OUT / f"{name}.png"))
            print(f"  wrote assets/og/{name}.png")
        br.close()
    # THE PICTURES CARRY THE DOMAIN, AND NOTHING COULD READ A PICTURE. The
    # cards were drawn 2026-08-29 and the domain moved on 09-02; every link
    # preview still said solesourcejobs.com five weeks later, because the
    # domain guard reads text. This record is the text it can read:
    # selftest.check_share_cards refuses cards drawn for another domain.
    (OUT / "rendered.json").write_text(json.dumps({
        "domain": brand["domain"], "name": brand["name"],
        "rendered_on": dt.date.today().isoformat(),
        "orgs": orgs, "hiring": hiring,
        # the words drawn, which the domain guard and the copy guards cannot
        # read off the pixels; check_share_cards holds them to CARDS
        "cards": {name: [title, sub] for name, (title, sub) in CARDS.items()}},
        indent=1) + "\n")
    print("  wrote assets/og/rendered.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
