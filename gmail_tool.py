#!/usr/bin/env python3
"""
gmail_tool — access to YOUR Gmail via the official Gmail API.

One-time setup (README.md): enable the Gmail API on your Google Cloud
project and authorize once via authorize_paste.py. The token lives in
token-gmail.json next to this file (gitignored, private to this box).

Usage (run from this directory):
    gmail_tool.py recent [N]           latest N messages (default 10)
    gmail_tool.py unread [N]           latest N unread
    gmail_tool.py search "Q" [N]       Gmail search: from:, newer_than:, has:attachment…
    gmail_tool.py read <MESSAGE_ID>    one full message (text body)
    gmail_tool.py labels               your labels with counts
    gmail_tool.py trash <ID> [ID…]     move to trash (recoverable for 30 days)
    gmail_tool.py untrash <ID> [ID…]   restore from trash
    gmail_tool.py archive <ID> [ID…]   remove from inbox
    gmail_tool.py mark-read <ID> [ID…] / mark-unread <ID> [ID…]
    gmail_tool.py bulk --query "Q" --action trash|read|archive [--yes]
                                       bulk action; dry-runs (count only)
                                       until --yes is passed

Scope: gmail.modify — read everything; trash/archive/label/mark-read.
NO permanent deletion: everything lands in the trash, recoverable for
30 days until Gmail purges it.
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
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def get_credentials() -> Credentials:
    if not TOKEN_FILE.exists():
        die("no token-gmail.json — run: .venv/bin/python authorize_paste.py start --service gmail")
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    except Exception as e:
        die(f"token-gmail.json unreadable ({e}) — re-run authorize_paste.py start --service gmail")
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as e:
            die(f"token refresh failed ({e}) — re-run authorize_paste.py start --service gmail")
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
        if b"insufficientPermissions" in body or b"ACCESS_TOKEN_SCOPE" in body:
            die("the current token lacks write permission — re-consent:\n"
                ".venv/bin/python authorize_paste.py start --service gmail")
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
    print("\nfull text: gmail_tool.py read <MESSAGE_ID>")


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


def for_each_id(service, ids, fn, verb):
    for mid in ids:
        fn(mid)
        print(f"{verb}: {mid}")
    print(f"done — {len(ids)} message(s) {verb}ed")


def cmd_bulk(service, args):
    ids, token = [], None
    while True:
        resp = api(service.users().messages().list(
            userId="me", q=args.query, maxResults=500, pageToken=token))
        ids += [m["id"] for m in resp.get("messages", [])]
        token = resp.get("nextPageToken")
        if not token or len(ids) >= args.max:
            break
    ids = ids[:args.max]
    if not ids:
        print("(no messages match)")
        return
    if not args.yes:
        print(f"DRY RUN — {len(ids)} message(s) match {args.query!r}")
        print("sample:")
        for mid in ids[:5]:
            print("  " + brief(service, mid))
        if len(ids) > 5:
            print(f"  … and {len(ids) - 5} more")
        print(f"\nnothing was changed. to apply '{args.action}' to all of them, re-run with --yes")
        return
    actions = {
        "trash":   (["TRASH"], ["INBOX"]),
        "read":    ([], ["UNREAD"]),
        "archive": ([], ["INBOX"]),
    }
    add, remove = actions[args.action]
    done = 0
    for i in range(0, len(ids), 1000):
        chunk = ids[i:i + 1000]
        api(service.users().messages().batchModify(
            userId="me", body={"ids": chunk,
                               "addLabelIds": add,
                               "removeLabelIds": remove}))
        done += len(chunk)
        print(f"  {done}/{len(ids)} {args.action}ed…")
    print(f"done — {len(ids)} message(s) {args.action}ed "
          f"(trash is recoverable for 30 days)")


# ------------------------------------------------------------------ main

def main():
    p = argparse.ArgumentParser(description="Gmail access via the official API (read + trash/archive/labels).")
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

    for name, help_ in (("trash", "move to trash (recoverable 30 days)"),
                        ("untrash", "restore from trash"),
                        ("archive", "remove from inbox"),
                        ("mark-read", "mark as read"),
                        ("mark-unread", "mark as unread")):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("ids", nargs="+", help="one or more message IDs")

    sp = sub.add_parser("bulk", help="apply an action to every message matching a query")
    sp.add_argument("--query", required=True, help='Gmail query, e.g. "category:promotions older_than:180d"')
    sp.add_argument("--action", choices=["trash", "read", "archive"], required=True)
    sp.add_argument("--max", type=int, default=5000, help="hard cap (default 5000)")
    sp.add_argument("--yes", action="store_true", help="actually apply (default is a dry run)")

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
    elif args.cmd == "trash":
        for_each_id(service, args.ids,
                    lambda m: api(service.users().messages().trash(userId="me", id=m)),
                    "trash")
    elif args.cmd == "untrash":
        for_each_id(service, args.ids,
                    lambda m: api(service.users().messages().untrash(userId="me", id=m)),
                    "untrash")
    elif args.cmd == "archive":
        for_each_id(service, args.ids,
                    lambda m: api(service.users().messages().modify(
                        userId="me", id=m, body={"removeLabelIds": ["INBOX"]})),
                    "archive")
    elif args.cmd == "mark-read":
        for_each_id(service, args.ids,
                    lambda m: api(service.users().messages().modify(
                        userId="me", id=m, body={"removeLabelIds": ["UNREAD"]})),
                    "mark-read")
    elif args.cmd == "mark-unread":
        for_each_id(service, args.ids,
                    lambda m: api(service.users().messages().modify(
                        userId="me", id=m, body={"addLabelIds": ["UNREAD"]})),
                    "mark-unread")
    elif args.cmd == "bulk":
        cmd_bulk(service, args)


if __name__ == "__main__":
    main()
