#!/usr/bin/env python3
"""WEB BOT AUTH: a crawler request can say, with a signature, that it is us
(owner, 2026-12-19: "set up the Cloudflare verified bot for Gusto"). PAUSED
since 2026-12-23 until Cloudflare verifies the key: CLOUDFLARE_VERIFIED, below.

Some sites answer our crawler with Cloudflare's challenge (Gusto's boards, a
403 with cf-mitigated: challenge). Cloudflare lets a site wave through bots it
has VERIFIED, and its way of verifying one is Web Bot Auth: the bot signs each
request (RFC 9421 HTTP Message Signatures) with an Ed25519 key whose public half
it publishes at a fixed address on its own site, and registers that address
with Cloudflare once. A site that allows verified bots can then tell the
request is SLED JOBS's crawler and not something wearing its name.

THIS IS IDENTIFICATION, NEVER A WAY AROUND A REFUSAL. Signing changes no retry,
no pacing, no robots.txt rule and no challenge handling: a site that still
refuses us is still refused, and the User-Agent stays the crawler's own
(product token govtech-dock, which robots.txt rules match).

THE THREE HEADERS (Cloudflare's form, checked 2026-12-19, followed where the
newer IETF drafts differ):
    Signature-Agent: "https://sledjobs.com"         (a bare quoted string)
    Signature-Input: sig1=("@authority" "signature-agent");created=..;expires=..;
                     keyid="<JWK thumbprint>";alg="ed25519";nonce="..";tag="web-bot-auth"
    Signature:       sig1=:<base64 Ed25519 signature>:
over the base
    "@authority": <host[:port when not the scheme's own]>
    "signature-agent": "https://sledjobs.com"
    "@signature-params": <Signature-Input after "sig1=">

WHERE THE KEY LIVES. The environment's WEB_BOT_AUTH_KEY (PEM text: the GitHub
repository secret of that name, handed to each crawling step), else the
owner's file ~/.config/sledjobs/web_bot_auth_ed25519.pem. Neither there, or the
cryptography package missing: signing is off and every crawl is exactly what
it was. The key is read only to sign; nothing here prints, logs or writes it.

ONE HOOK (install, called when ats.py is imported): requests' HTTPAdapter.send,
which every requests call in the crawler passes through - requests.get, a
Session, and each redirect hop, which is signed again for its own host. Only a
request carrying the crawler's User-Agent is signed, and never one to an API
(the model's, the mail provider's, GitHub's, Cloudflare's). The headless
browser (Playwright: render_fetch, render_floor, discover_js, find_site_boards,
page_reader) is not signed, and /crawler says so. A signature that fails to
sign goes out bare: the request is sent unsigned, and one fixed line (the
error's type, never its text) says so once a process.

THE KEY DIRECTORY, https://sledjobs.com/.well-known/http-message-signatures-
directory, is a Pages Function serving functions/_bot_directory.js, which
`python3 scripts/bot_auth.py --sign-directory` writes (run on the owner's Mac,
with the key) - a signature valid for a year. 45 days before it runs out the
watchdog raises it every night (an issue assigned to the owner) and a self-test
run by a person or by selftest.yml fails; a crawling workflow's pre-flight
self-test only notes it, so a deadline weeks away never stops a crawl. A
directory that has expired, or does not verify, fails every self-test.

SIGNING IS PAUSED UNTIL CLOUDFLARE VERIFIES THE KEY (owner, 2026-12-23:
"Pause signing until verified (Recommended)" - "Add an on/off switch and leave
signing off until Cloudflare approves the form. The crawler still names itself
on every request, as it did for months before 20 Dec."). Measured 2026-12-23
from the owner's Mac: Workday's job sites (*.myworkdayjobs.com, behind
Cloudflare) answered every SIGNED request with Cloudflare's challenge (HTTP 429,
cf-mitigated: challenge) - a bot claiming an identity Cloudflare cannot yet
check - while the SAME request UNSIGNED, same User-Agent, same machine, same
minute, read fine (Badger Meter 27 roles, Mitel 44). From the first signed run
(2026-12-20) the Mac's Workday job read only the tenants not behind Cloudflare.
So CLOUDFLARE_VERIFIED below is the owner's switch: "" (today) and nothing is
signed - should_sign() says no to every request and the crawler sends no
Signature-Agent, Signature-Input or Signature at all; its User-Agent, robots.txt
and pacing are unchanged. The key, the key directory (--sign-directory) and the
directory's expiry watchdog stay as they are: Cloudflare must still be able to
fetch the directory to verify us. When the owner says Cloudflare approved the
key, it is set to his dated words ("YYYY-MM-DD owner: Cloudflare verified ..."
or approved, and no not/never/yet/waiting/pending; any other value - True,
"yes", a status note - leaves signing off and fails the self-test) and
signing returns exactly as before. Before that, `--try URL` sends ONE signed
GET whatever the switch says, to test a signed read on purpose (CLAUDE.md, Web
Bot Auth, has the steps) - from GitHub Actions only, and never of a host the
run holds refused (2026-12-25, the owner: "comply with cloudflare": a target
that refused the crawler is not asked from another machine or network, and
the owner's Mac is one).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse

# RUN AS A SCRIPT (`python3 scripts/bot_auth.py --try URL`) THIS FILE IS
# __main__, and ats.py's `import bot_auth` would load a SECOND copy whose hook
# reads its own _ONE and never sees --try's flag: the one GET went out unsigned
# (blind review, 2026-12-23). So the script is the module `import bot_auth` finds.
if __name__ == "__main__":
    sys.modules.setdefault("bot_auth", sys.modules[__name__])

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import brand  # noqa: E402  the domain lives in data/brand.json

SIGNATURE_AGENT = brand.SITE
DIRECTORY_AUTHORITY = brand.DOMAIN
DIRECTORY_PATH = "/.well-known/http-message-signatures-directory"
TOKEN = "govtech-dock"                   # the product token in ats.UA
KEY_ENV = "WEB_BOT_AUTH_KEY"
KEY_FILE = pathlib.Path(".config") / "sledjobs" / "web_bot_auth_ed25519.pem"   # under HOME
EXPIRES_IN = 300                         # a request's signature: five minutes
DIRECTORY_DAYS = 365                     # the directory's own signature: a year
DIRECTORY_WARN_DAYS = 45
ROOT = pathlib.Path(__file__).resolve().parent.parent
DIRECTORY_FILE = ROOT / "functions" / "_bot_directory.js"
HEADERS = ("Signature", "Signature-Input", "Signature-Agent")
REQUEST_TAG = "web-bot-auth"
DIRECTORY_TAG = "http-message-signatures-directory"

# Never signed, whatever the User-Agent says: hosts we call as an API, not
# pages we crawl. A host matches itself and anything under it.
NEVER_SIGN = ("anthropic.com", "resend.com", "github.com", "githubusercontent.com",
              "api.cloudflare.com", "cloudflareaccess.com")

# THE OWNER'S SWITCH (2026-12-23, "Pause signing until verified"): "" = no
# request is signed. Set it only to the owner's own dated words that Cloudflare
# verified the key, e.g. "2027-01-05 owner: Cloudflare approved the form".
CLOUDFLARE_VERIFIED = ""

_LOCK = threading.Lock()
_ONE = threading.local()                 # --try: this thread's one signed GET (.on, and .k its key)
_UNSET = object()
_KEY = _UNSET                            # the loaded key, None (off), or _UNSET (not looked yet)
_SAID_FAILED = False                     # the signing-failed line, said once a process


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def thumbprint(jwk: dict) -> str:
    """RFC 7638 JWK thumbprint (SHA-256, base64url, no padding) of an OKP key
    (RFC 8037): the required members crv, kty, x, in that order, no spaces."""
    canon = json.dumps({"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"]},
                       separators=(",", ":"), sort_keys=True)
    return b64url(hashlib.sha256(canon.encode("utf-8")).digest())


def _crypto():
    """The cryptography pieces, or None when the package is not installed."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        return None
    return serialization, Ed25519PrivateKey


def load_key(environ=None, home=None):
    """The Ed25519 private key, or None (signing off). Never raises, never
    prints the key: a key that will not load says so in one fixed line."""
    c = _crypto()
    if c is None:
        return None
    serialization, ed = c
    environ = os.environ if environ is None else environ
    pem = (environ.get(KEY_ENV) or "").strip()
    if not pem:
        try:
            path = pathlib.Path(home if home is not None else pathlib.Path.home()) / KEY_FILE
            pem = path.read_text().strip() if path.is_file() else ""
        except OSError:
            pem = ""
    if not pem:
        return None
    if "\\n" in pem and "\n" not in pem:          # a secret pasted with its newlines escaped
        pem = pem.replace("\\n", "\n")
    try:
        key = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    except Exception:                              # noqa: BLE001 - no detail: it could quote the key
        key = None
    if not isinstance(key, ed):
        print("bot_auth: the Web Bot Auth key is not an Ed25519 private key in PEM; "
              "requests go unsigned", file=sys.stderr)
        return None
    return key


def key():
    """The process's key, loaded once."""
    global _KEY
    if _KEY is _UNSET:
        with _LOCK:
            if _KEY is _UNSET:
                _KEY = load_key()
    return _KEY


def use_key(k) -> None:
    """Set the key outright (None = signing off). For a test, and for the
    self-test, which never signs with the owner's key."""
    global _KEY
    _KEY = k


def public_jwk(k) -> dict:
    from cryptography.hazmat.primitives import serialization
    raw = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"crv": "Ed25519", "kty": "OKP", "x": b64url(raw)}


def keyid(k) -> str:
    return thumbprint(public_jwk(k))


def authority(url: str) -> str:
    """RFC 9421 @authority: the host, lowercase, with the port only when it is
    not the scheme's own."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port is not None and port != {"http": 80, "https": 443}.get(parts.scheme.lower()):
        host = f"{host}:{port}"
    return host


def _nonce() -> str:
    return base64.b64encode(os.urandom(64)).decode("ascii")


def request_params(kid: str, created: int, nonce: str) -> str:
    return (f'("@authority" "signature-agent");created={created};expires={created + EXPIRES_IN};'
            f'keyid="{kid}";alg="ed25519";nonce="{nonce}";tag="{REQUEST_TAG}"')


def request_base(auth: str, params: str) -> str:
    return "\n".join([f'"@authority": {auth}',
                      f'"signature-agent": "{SIGNATURE_AGENT}"',
                      f'"@signature-params": {params}'])


def sign_request_headers(url: str, *, k=_UNSET, now: int | None = None, nonce: str | None = None) -> dict:
    """The three headers for one request to `url`, or {} when signing is off."""
    k = key() if k is _UNSET else k
    if k is None:
        return {}
    created = int(time.time()) if now is None else int(now)
    params = request_params(keyid(k), created, nonce or _nonce())
    sig = k.sign(request_base(authority(url), params).encode("utf-8"))
    return {"Signature-Agent": f'"{SIGNATURE_AGENT}"',
            "Signature-Input": f"sig1={params}",
            "Signature": f"sig1=:{base64.b64encode(sig).decode('ascii')}:"}


def _never(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in NEVER_SIGN)


def switch_problem(value) -> str | None:
    """What is wrong with a CLOUDFLARE_VERIFIED value (None = nothing): it is
    "" (off), or the owner's dated words in one form - "YYYY-MM-DD owner:
    Cloudflare verified ..." (or approved) - with no word that takes it back
    (not, never, yet, waiting, pending ...). True, "yes" or "on" are not, and
    neither is a status note that happens to hold a date and "verified"."""
    import re
    if value == "" and isinstance(value, str):
        return None
    if not isinstance(value, str):
        return f"it is a {type(value).__name__}, not \"\" or the owner's dated words"
    if not re.search(r"\b20\d\d-[01]\d-[0-3]\d\b", value):
        return "it carries no date (YYYY-MM-DD)"
    if not re.search(r"\b(verified|approved)\b", value, re.I):
        return "it does not say verified or approved"
    if not re.match(r"20\d\d-[01]\d-[0-3]\d owner: Cloudflare (verified|approved)\b", value):
        return "it does not start \"YYYY-MM-DD owner: Cloudflare verified\" (or approved)"
    # a status note is not his word: "2026-12-30 still waiting: Cloudflare has
    # not verified the key" names a date and "verified" and must stay off
    m = re.search(r"\b(not|never|no|yet|waiting|awaiting|pending|unverified|unapproved|"
                  r"rejected|refused|denied|requested)\b|n't\b", value, re.I)
    if m:
        return f"it says {m.group(0)!r}: a status note, not the owner's word that Cloudflare verified the key"
    return None


def signing_on() -> bool:
    """The owner's switch: on only for his dated words; "" or anything that is
    not his dated words is off."""
    v = CLOUDFLARE_VERIFIED
    return isinstance(v, str) and v != "" and switch_problem(v) is None


def _crawler_request(url: str, user_agent) -> bool:
    """Only the crawler's own requests: its User-Agent, an http(s) address, and
    not an API we call."""
    if isinstance(user_agent, bytes):
        user_agent = user_agent.decode("latin-1", "replace")
    if TOKEN not in str(user_agent or ""):
        return False
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return False
    return not _never(parts.hostname)


def should_sign(url: str, user_agent) -> bool:
    """Whether to sign this request: the owner's switch is on (or --try is
    sending its one signed GET on this thread), and it is the crawler's own."""
    if not (signing_on() or getattr(_ONE, "on", False)):
        return False
    return _crawler_request(url, user_agent)


def sign_prepared(request) -> None:
    """Sign one prepared request in place, for its OWN authority. A redirect
    hop arrives carrying the headers of the hop before it (requests copies
    them): those are dropped first, and the hop signed again or left bare."""
    h = request.headers
    if f'tag="{REQUEST_TAG}"' in str(h.get("Signature-Input") or ""):
        for name in HEADERS:
            h.pop(name, None)
    if not should_sign(request.url, h.get("User-Agent")):
        return
    h.update(sign_request_headers(request.url, k=getattr(_ONE, "k", _UNSET)))


def _say_failed(exc: BaseException) -> None:
    """One fixed line, once a process: signing failed and requests go out
    unsigned. The error's TYPE only - its text could quote the key."""
    global _SAID_FAILED
    if _SAID_FAILED:
        return
    _SAID_FAILED = True
    print(f"bot_auth: signing a request failed ({type(exc).__name__}); requests go unsigned",
          file=sys.stderr)


def install() -> None:
    """Wrap requests' HTTPAdapter.send once, so every request the crawler sends
    (requests.get, a Session, every redirect hop) passes through sign_prepared."""
    try:
        import requests.adapters as ra
    except ImportError:                                   # pragma: no cover
        return
    with _LOCK:
        if getattr(ra.HTTPAdapter.send, "_bot_auth", False):
            return
        original = ra.HTTPAdapter.send

        def send(self, request, *args, **kwargs):
            try:
                sign_prepared(request)
            except Exception as exc:                      # noqa: BLE001 - a signature never costs a request
                for name in HEADERS:
                    request.headers.pop(name, None)
                _say_failed(exc)
            return original(self, request, *args, **kwargs)

        send._bot_auth = True
        send._original = original
        ra.HTTPAdapter.send = send


# ---- the key directory --------------------------------------------------------

def directory_params(kid: str, created: int, expires: int, nonce: str) -> str:
    return (f'("@authority";req);alg="ed25519";keyid="{kid}";nonce="{nonce}";'
            f'tag="{DIRECTORY_TAG}";created={created};expires={expires}')


def directory_base(auth: str, params: str) -> str:
    return "\n".join([f'"@authority";req: {auth}', f'"@signature-params": {params}'])


def sign_directory(k, *, now: int | None = None, nonce: str | None = None) -> dict:
    created = int(time.time()) if now is None else int(now)
    expires = created + DIRECTORY_DAYS * 86400
    jwk = public_jwk(k)
    kid = thumbprint(jwk)
    params = directory_params(kid, created, expires, nonce or _nonce())
    sig = k.sign(directory_base(DIRECTORY_AUTHORITY, params).encode("utf-8"))
    return {"jwk": jwk, "keyid": kid,
            "signature_input": f"sig1={params}",
            "signature": f"sig1=:{base64.b64encode(sig).decode('ascii')}:",
            "created": created, "expires": expires}


def directory_js(d: dict) -> str:
    when = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d")  # noqa: E731
    return ("/* THE KEY DIRECTORY'S CONTENTS AND ITS SIGNATURE, served by\n"
            " * functions/.well-known/http-message-signatures-directory.js.\n"
            " * Written by `python3 scripts/bot_auth.py --sign-directory` (on the owner's Mac,\n"
            " * with the key); do not edit. Public material only: the public key, its\n"
            f" * thumbprint and a signature. Signed {when(d['created'])}, good until {when(d['expires'])}:\n"
            " * re-run the command before then (the watchdog raises it 45 days ahead). */\n"
            f"export const DIRECTORY = {json.dumps(d, indent=1, sort_keys=True)};\n")


def read_directory(path: pathlib.Path = DIRECTORY_FILE) -> dict | None:
    import re
    try:
        m = re.search(r"export const DIRECTORY = (\{.*?\});\n", path.read_text(), re.S)
        return json.loads(m.group(1)) if m else None
    except (OSError, ValueError):
        return None


def verify_directory(d: dict, *, now: int | None = None) -> list:
    """What is wrong with a directory record ([] = nothing): its JWK, thumbprint,
    Signature-Input and a signature that verifies for sledjobs.com."""
    import re
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    problems = []
    jwk = d.get("jwk") or {}
    if set(jwk) != {"crv", "kty", "x"} or jwk.get("crv") != "Ed25519" or jwk.get("kty") != "OKP":
        problems.append(f"the JWK is not a bare Ed25519 public key: members {sorted(jwk)}")
        return problems
    kid = thumbprint(jwk)
    if d.get("keyid") != kid:
        problems.append("keyid is not the JWK's thumbprint")
    si = str(d.get("signature_input") or "")
    m = re.fullmatch(r'sig1=\("@authority";req\);alg="ed25519";keyid="([^"]+)";nonce="([A-Za-z0-9+/=]+)";'
                     r'tag="http-message-signatures-directory";created=(\d+);expires=(\d+)', si)
    if not m or m.group(1) != kid:
        problems.append(f"Signature-Input is not the directory form for this key: {si[:80]!r}")
        return problems
    created, expires = int(m.group(3)), int(m.group(4))
    if created != d.get("created") or expires != d.get("expires"):
        problems.append("created/expires disagree with the Signature-Input")
    now = int(time.time()) if now is None else now
    if created > now + 60:
        problems.append("created is in the future")
    if expires <= now:
        problems.append("the signature has expired: Cloudflare refuses the directory")
    sm = re.fullmatch(r"sig1=:([A-Za-z0-9+/=]+):", str(d.get("signature") or ""))
    if not sm:
        problems.append("Signature is not sig1=:<base64>:")
        return problems
    pub = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(jwk["x"] + "=="))
    try:
        pub.verify(base64.b64decode(sm.group(1)),
                   directory_base(DIRECTORY_AUTHORITY, si[len("sig1="):]).encode("utf-8"))
    except Exception:                                      # noqa: BLE001
        problems.append(f"the signature does not verify for @authority {DIRECTORY_AUTHORITY}")
    return problems


def days_left(d: dict, *, now: float | None = None) -> float:
    """Days until a directory record's signature runs out (negative: it has)."""
    now = time.time() if now is None else now
    try:
        return (int(d.get("expires") or 0) - now) / 86400
    except (TypeError, ValueError):
        return float("-inf")


def expires_soon(d: dict, *, now: float | None = None) -> bool:
    """Inside the DIRECTORY_WARN_DAYS before the signature runs out."""
    return days_left(d, now=now) < DIRECTORY_WARN_DAYS


def status_line(k) -> str:
    """Whether requests are signed, and why: the owner's switch, then the key."""
    v = CLOUDFLARE_VERIFIED
    if not signing_on():
        why = ("CLOUDFLARE_VERIFIED is \"\": paused until Cloudflare verifies the key (owner, 2026-12-23)"
               if v == "" and isinstance(v, str) else
               f"CLOUDFLARE_VERIFIED is not \"\" or the owner's dated words ({switch_problem(v)})")
        have = (f"key loaded, keyid {keyid(k)}; --try URL still sends one signed GET" if k is not None
                else "no key")
        return f"signing OFF: {why}; {have}"
    if k is None:
        return f"signing off (no key); CLOUDFLARE_VERIFIED: {v!r}"
    return f"signing ON, keyid {keyid(k)}; CLOUDFLARE_VERIFIED: {v!r}"


def try_signed(url: str, *, k=_UNSET, out=None) -> int:
    """ONE signed GET of `url`, whatever the switch says: the crawler's own
    User-Agent, robots.txt asked first as the crawler asks it (that request
    is signed only if the switch is on), the host's pace kept, no retry and no
    redirect followed, and never a Workday host while the Mac's own Workday
    job reads. Prints the status and whether cf-mitigated was set - never the
    key or a signature header's value. 0 = a 2xx with no cf-mitigated; 1 =
    anything else; 2 = it could not be tried.

    ONLY ON GITHUB ACTIONS, AND NEVER OF A HOST THE RUN HOLDS REFUSED
    (2026-12-25, the owner: "comply with cloudflare"). The crawler asks from
    GitHub's runners; a --try from the owner's Mac or any other machine is a
    request from another network, and a target that refused the crawler is
    not asked from one. So it refuses, asking nothing (exit 2), unless
    GITHUB_ACTIONS is 'true', and refuses a host ats.refused_host() names."""
    out = sys.stdout if out is None else out
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("not tried: --try runs on GitHub Actions only (GITHUB_ACTIONS is not 'true'). A target that "
              "refused the crawler is not asked from another machine or network (owner, 2026-12-25: "
              "\"comply with cloudflare\"); nothing was asked", file=sys.stderr)
        return 2
    k = key() if k is _UNSET else k
    if k is None:
        print(f"no key: set {KEY_ENV} or put it at ~/{KEY_FILE}", file=sys.stderr)
        return 2
    import requests
    import ats                                            # the User-Agent, the pace; installs the hook
    import robots
    # the flag goes on the module whose hook is installed (the one ats imported),
    # never only on this file's copy: see the top of the file
    live = sys.modules.get("bot_auth") or sys.modules[__name__]
    ua = ats.UA["User-Agent"]
    if not _crawler_request(url, ua):
        print(f"not a page the crawler signs (http(s), not an API): {url}", file=sys.stderr)
        return 2
    earlier = ats.refused_host(url)
    if earlier:
        print(f"not tried: {ats.refusal_key(url)} refused the crawler earlier this run ({earlier[:120]}); "
              f"nothing more is sent there", file=out)
        return 2
    if ats._gate_key(url) == "workday":
        # never in the middle of the Mac's own Workday read (23:40, 07:10): a
        # lock that cannot be asked is taken as a read running, as the door does
        try:
            busy = ats.workday_job_reading()
        except OSError as exc:
            busy, why = True, f"its lock cannot be asked ({type(exc).__name__})"
        else:
            why = "the Mac's Workday read is running"
        if busy:
            print(f"not tried: {why}; try again once it has finished", file=out)
            return 1
    v = robots.verdict(url)
    if not v.ok:
        print(f"not tried: {v.why}", file=out)
        return 1
    try:
        ats._host_gate(url)                               # the host's pace, as the crawler keeps it
    except Exception as exc:                              # noqa: BLE001 - a gate that says not now
        print(f"not tried: the crawler's gate held it ({type(exc).__name__})", file=out)
        return 1
    live._ONE.on, live._ONE.k = True, k
    try:
        r = requests.get(url, headers=dict(ats.UA), timeout=ats.TIMEOUT, allow_redirects=False, stream=True)
    except requests.RequestException as exc:
        ats.heard(url, None)                              # (no answer: the gate's probe, if this was it)
        print(f"no answer: {type(exc).__name__}", file=out)
        return 1
    finally:
        live._ONE.on, live._ONE.k = False, _UNSET
    try:
        signed = all(n in r.request.headers for n in HEADERS)
        mitigated = r.headers.get("cf-mitigated")
        # A REFUSAL HERE IS A REFUSAL (2026-12-25, the owner: "comply with
        # cloudflare"): read as every crawler answer is read (ats._answer_refuses:
        # a 401 or 403 refuses the host, a challenge at any status too), and a
        # 429 held at the gate as any 429 is, so this one GET is the last one
        # the host is sent while it refuses - for the job, and by the ledger
        # after it
        try:
            ats._answer_refuses(url, r, read=False)
        except ats.Challenged:
            mitigated = mitigated or "a challenge"
        if r.status_code == 429:
            ats._held(url, r)
    finally:
        r.close()
    where = " (a redirect, not followed)" if 300 <= r.status_code < 400 else ""
    print(f"HTTP {r.status_code}{where}; cf-mitigated: {mitigated if mitigated else 'not set'}; "
          f"sent signed: {'yes' if signed else 'NO (signing failed)'}", file=out)
    return 0 if signed and 200 <= r.status_code < 300 and not mitigated else 1


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sign-directory", action="store_true",
                    help=f"sign the key directory for a year and write {DIRECTORY_FILE.relative_to(ROOT)}")
    ap.add_argument("--status", action="store_true",
                    help="say whether signing is on and why (the owner's switch), and the key's id")
    ap.add_argument("--try", dest="try_url", metavar="URL",
                    help="send ONE signed GET of URL whatever the switch says (robots.txt asked first, no "
                         "retry, no redirect followed); print its status and whether cf-mitigated was set")
    a = ap.parse_args(argv)
    if _crypto() is None:
        print("the cryptography package is not installed (pip install -r requirements.txt)", file=sys.stderr)
        return 2
    k = key()
    if a.sign_directory:
        if k is None:
            print(f"no key: set {KEY_ENV} or put it at ~/{KEY_FILE}", file=sys.stderr)
            return 2
        d = sign_directory(k)
        bad = verify_directory(d)
        if bad:
            print("refused: " + "; ".join(bad), file=sys.stderr)
            return 1
        DIRECTORY_FILE.write_text(directory_js(d))
        print(f"wrote {DIRECTORY_FILE.relative_to(ROOT)}: keyid {d['keyid']}, good until "
              f"{dt.datetime.fromtimestamp(d['expires'], dt.timezone.utc):%Y-%m-%d}")
        return 0
    if a.try_url:
        return try_signed(a.try_url, k=k)
    print(status_line(k))
    return 0


if __name__ == "__main__":
    sys.exit(main())
