#!/usr/bin/env python3
"""
gmail_read — read-only access to YOUR Gmail via the official Gmail API.

One-time setup (README.md): enable the Gmail API on your Google Cloud
project and authorize once via authorize_paste.py. The token lives in
token.json next to this file (gitignored, private to this box).

Usage (run from this directory):
    gmail_read.py recent [N]          latest N messages (default 10)
    gmail_read.py unread [N]          latest N unread
    gmail_read.py search "Q" [N]      Gmail search: from:, newer_than:, has:attachment…
    gmail_read.py read <MESSAGE_ID>   one full message (text body)
    gmail_read.py labels              your labels with counts

Scope: gmail.readonly — read only. No send, no modify, no delete.
"""
from __future__ import annotations

import argparse
import base64
import re
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "token-gmail.json"
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def get_credentials() -> Credentials:
    if not TOKEN_FILE.exists():
        die("no token-gmail.json — run: .venv/bin/python authorize_paste.py start --service gmail")
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    except Exception as e:
        die(f"token.json unreadable ({e}) — re-run authorize_paste.py start")
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as e:
            die(f"token refresh failed ({e}) — re-run authorize_paste.py start")
        TOKEN_FILE.write_text(creds.to_json())
    return creds


def api(request):
    try:
        return request.execute()
    except HttpError as e:
        body = getattr(e, "content", b"") or b""
        if isinstance(body, str):
            body = body.encode()
        if b"accessNotConfigured" in body or b"SERVICE_DISABLED" in body:
            die("Gmail API is not enabled on your Google Cloud project.\n"
                "Console → APIs & Services → Library → Gmail API → Enable, "
                "then re-run.")
        status = getattr(getattr(e, "resp", None), "status", 0) or 0
        die(f"Gmail API error (HTTP {status}): "
            f"{body[:300].decode('utf-8', errors='replace')}")


# ------------------------------------------------------------------ parsing

def decode_part(part):
    data = part.get("body", {}).get("data")
    if not data:
        return ""
    return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")


def body_text(payload):
    """Prefer text/plain; fall back to crudely stripped text/html."""
    plain, html = [], []

    def walk(p):
        mime = p.get("mimeType", "")
        if p.get("body", {}).get("data"):
            if mime == "text/plain":
                plain.append(decode_part(p))
            elif mime == "text/html":
                html.append(decode_part(p))
        for sub in p.get("parts", []) or []:
            walk(sub)

    walk(payload)
    if plain:
        return "\n".join(plain)
    if html:
        text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", "\n".join(html))
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        return re.sub(r"[ \t]+", " ", text).strip()
    return ""


def header(msg, name):
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


# ------------------------------------------------------------------ commands

def brief(service, mid):
    m = api(service.users().messages().get(
        userId="me", id=mid, format="metadata",
        metadataHeaders=["From", "Subject", "Date"]))
    date = (header(m, "Date") or "?")[:22]
    frm = (header(m, "From") or "?")
    if "<" in frm:
        frm = frm.split("<")[0].strip().strip('"') or frm
    frm = frm[:28]
    subj = (header(m, "Subject") or "(no subject)")[:60]
    return f"{m['id']}  {date:<22} {frm:<28} {subj}"


def list_messages(service, query, n):
    n = max(1, min(n, 100))
    resp = api(service.users().messages().list(userId="me", q=query, maxResults=n))
    ids = [x["id"] for x in resp.get("messages", [])]
    if not ids:
        print("(no messages found)" + (f" for {query!r}" if query else ""))
        return
    print(f"{len(ids)} message(s)" + (f" matching {query!r}" if query else "") + ":")
    for mid in ids:
        print(brief(service, mid))
    print("\nfull text: gmail_read.py read <MESSAGE_ID>")


def read_message(service, mid, max_chars):
    m = api(service.users().messages().get(userId="me", id=mid, format="full"))
    print(f"From:    {header(m, 'From')}")
    print(f"To:      {header(m, 'To')}")
    print(f"Date:    {header(m, 'Date')}")
    print(f"Subject: {header(m, 'Subject')}")
    print(f"Labels:  {', '.join(m.get('labelIds', []))}")
    print("-" * 72)
    text = body_text(m.get("payload", {}))
    if not text:
        text = f"(no text body — snippet: {m.get('snippet', '')})"
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n…[truncated {len(text) - max_chars} chars]"
    print(text)


def list_labels(service):
    resp = api(service.users().labels().list(userId="me"))
    labels = sorted(resp.get("labels", []), key=lambda x: x.get("name", "").upper())
    for lab in labels:
        det = api(service.users().labels().get(userId="me", id=lab["id"]))
        print(f"{det.get('name', ''):32} total={det.get('messagesTotal')} "
              f"unread={det.get('messagesUnread')}")


# ------------------------------------------------------------------ main

def main():
    p = argparse.ArgumentParser(description="Read-only Gmail access via the Gmail API.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("recent", help="latest messages")
    sp.add_argument("n", nargs="?", type=int, default=10)
    sp = sub.add_parser("unread", help="latest unread messages")
    sp.add_argument("n", nargs="?", type=int, default=10)
    sp = sub.add_parser("search", help="Gmail search (from:, newer_than:, has:attachment…)")
    sp.add_argument("query")
    sp.add_argument("n", nargs="?", type=int, default=10)
    sp = sub.add_parser("read", help="one full message by ID")
    sp.add_argument("message_id")
    sp.add_argument("--max-chars", type=int, default=20000)
    sub.add_parser("labels", help="list labels with counts")

    args = p.parse_args()
    service = build("gmail", "v1", credentials=get_credentials())

    if args.cmd == "recent":
        list_messages(service, "", args.n)
    elif args.cmd == "unread":
        list_messages(service, "is:unread", args.n)
    elif args.cmd == "search":
        list_messages(service, args.query, args.n)
    elif args.cmd == "read":
        read_message(service, args.message_id, args.max_chars)
    elif args.cmd == "labels":
        list_labels(service)


if __name__ == "__main__":
    main()
