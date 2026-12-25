#!/usr/bin/env python3
"""
authorize_paste.py — one-time OAuth consent per Google service.

Headless-box friendly paste-back flow. All services share the single
'google-connection' OAuth client (client_secret.json) and its consent
screen; each service keeps its own narrowly-scoped token file.

    .venv/bin/python authorize_paste.py start --service gmail
        Prints a consent URL. Open it on ANY device, allow. The browser
        lands on http://localhost:<port>/ which will NOT load — expected.
        Copy the FULL address-bar URL.

    .venv/bin/python authorize_paste.py finish --service gmail '<pasted URL>'
        Exchanges the code (this box -> Google directly), saves the token.

Built-in services: youtube (port 8095), gmail (port 8096). Any other
Google API works via --scope/--port/--token once its API is enabled on
the project — see README.md "Adding more services".
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from google_auth_oauthlib.flow import Flow

HERE = Path(__file__).resolve().parent

SERVICES = {
    "youtube": {
        "scope": "https://www.googleapis.com/auth/youtube.readonly",
        "port": 8095,
        "token": "token-youtube.json",
        "hint": ".venv/bin/python yt_export.py",
    },
    "gmail": {
        "scope": "https://www.googleapis.com/auth/gmail.readonly",
        "port": 8096,
        "token": "token-gmail.json",
        "hint": ".venv/bin/python gmail_read.py recent 10",
    },
}


def cmd_start(args):
    svc = SERVICES.get(args.service, {})
    scope = args.scope or svc.get("scope")
    port = args.port or svc.get("port")
    token = args.token or svc.get("token") or f"token-{args.service}.json"
    if not scope:
        sys.exit(f"error: no built-in scope for {args.service!r} — pass --scope")
    if not port:
        sys.exit(f"error: no built-in port for {args.service!r} — pass --port")
    secrets_path = HERE / args.client_secrets
    if not secrets_path.exists():
        sys.exit(f"error: {secrets_path} not found — place the OAuth desktop "
                 "client JSON here as client_secret.json (see README.md).")
    flow = Flow.from_client_secrets_file(str(secrets_path), [scope],
                                         redirect_uri=f"http://localhost:{port}/")
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url, state = flow.authorization_url(
        access_type="offline", prompt="consent",
        code_challenge=challenge, code_challenge_method="S256")
    (HERE / f".auth-state-{args.service}.json").write_text(json.dumps({
        "verifier": verifier, "state": state,
        "client_secrets": str(secrets_path), "scope": scope,
        "port": port, "token": token,
    }))
    print(f"Service: {args.service}   (scope: {scope})")
    print()
    print("STEP 1 — open this URL in any browser, on any device:")
    print()
    print(url)
    print()
    print("If Google warns the app is unverified: Advanced -> Go to <your app name> (unsafe).")
    print(f"STEP 2 — after allowing, the browser lands on http://localhost:{port}/…")
    print("          and the page will not load. That is expected.")
    print("STEP 3 — copy the FULL URL from the address bar, then run here:")
    print(f"          .venv/bin/python authorize_paste.py finish --service {args.service} '<pasted URL>'")


def cmd_finish(args):
    sf = HERE / f".auth-state-{args.service}.json"
    try:
        st = json.loads(sf.read_text())
    except FileNotFoundError:
        sys.exit(f"error: no pending authorization for {args.service!r} — run 'start' first.")
    q = parse_qs(urlparse(args.url).query)
    if q.get("state", [None])[0] != st["state"]:
        sys.exit("error: state mismatch — run 'start' again and use the fresh URL.")
    code = q.get("code", [None])[0]
    if not code:
        sys.exit("error: no ?code= in that URL — copy the whole address, "
                 "including the query string after the '?'.")
    flow = Flow.from_client_secrets_file(st["client_secrets"], [st["scope"]],
                                         redirect_uri=f"http://localhost:{st['port']}/")
    try:
        flow.fetch_token(code=code, code_verifier=st["verifier"])
    except Exception as e:
        sys.exit(f"error: Google rejected the code (expired or already used: {e}).\n"
                 "Run 'start' again for a fresh URL.")
    token_path = HERE / st["token"]
    token_path.write_text(flow.credentials.to_json())
    sf.unlink(missing_ok=True)
    print(f"Authorization saved to {token_path} — you're done.")
    hint = SERVICES.get(args.service, {}).get("hint")
    if hint:
        print(f"Try: {hint}")


def main():
    p = argparse.ArgumentParser(
        description="One-time OAuth consent per service (paste-back flow).")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("start", help="print the consent URL")
    pf = sub.add_parser("finish", help="complete the exchange from the pasted URL")
    for sp in (ps, pf):
        sp.add_argument("--service", required=True,
                        help="built-in: youtube, gmail — or any label (with --scope/--port)")
        sp.add_argument("--scope", help="override the OAuth scope")
        sp.add_argument("--port", type=int, help="override the loopback port")
        sp.add_argument("--token", help="override the token filename")
        sp.add_argument("--client-secrets", default="client_secret.json")
    pf.add_argument("url", help="full http://localhost:PORT/... URL from the address bar")
    ps.set_defaults(func=cmd_start)
    pf.set_defaults(func=cmd_finish)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
