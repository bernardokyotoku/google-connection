#!/usr/bin/env python3
"""
yt_export — export YOUR YouTube account data: your playlists, liked videos,
watch later, and liked music.

Two access modes:

  personal — your playlists, liked videos, watch later (OAuth, one-time
             setup in README.md)
  channel   — any channel's PUBLIC playlists + uploads, using just a Google
              API key (picked up from $YT_API_KEY or ~/.dsh/.env — never
              printed, never committed)
  playlists — specific playlists by ID or URL; public AND unlisted ones work
              with just the API key; private ones need OAuth

    python3 yt_export.py                         # personal → out/<timestamp>/
    python3 yt_export.py --channel @somebody    # channel → out/<timestamp>/
    python3 yt_export.py --playlist PLxxxx URL   # playlists by id/url

What you get per run, inside out/<timestamp>/:
    export.json          everything, machine-readable
    playlists.csv        one row per playlist
    NN-<slug>.csv        one row per video, per your playlists (NN = order)
    liked-videos.csv     your likes (special playlist LL)
    watch-later.csv      WL — usually empty via API, see README
    liked-music.csv      LM (YouTube Music likes), if present
    summary.md           human-readable overview
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/youtube.readonly"]
PAGE_SIZE = 50  # API maximum for playlistItems.list

# Special playlists Google identifies by fixed IDs rather than your own:
#   LL = liked videos, WL = watch later, LM = liked music (YouTube Music)
SPECIALS = {
    "LL": ("liked-videos", "Liked videos"),
    "WL": ("watch-later", "Watch later"),
    "LM": ("liked-music", "Liked music (YouTube Music)"),
}

CSV_FIELDS = ["position", "videoId", "url", "title", "channel", "addedAt", "videoPublishedAt"]

# This box keeps its API keys in ~/.dsh/.env; only the YT_API_KEY line is read.
DEFAULT_ENV_FILE = Path.home() / ".dsh" / ".env"

API_CALLS = 0


def eprint(*args):
    print(*args, file=sys.stderr, flush=True)


def die(msg):
    eprint(f"error: {msg}")
    sys.exit(1)


# ---------------------------------------------------------------- API plumbing

def api(request, retries=7):
    """Execute a Data API request with backoff for transient errors.

    Every list method this script uses costs exactly 1 quota unit per call,
    so API_CALLS doubles as a quota estimate (10,000 units/day free tier).
    """
    global API_CALLS
    delay = 2
    for attempt in range(1, retries + 1):
        try:
            API_CALLS += 1
            return request.execute()
        except HttpError as e:
            status = getattr(getattr(e, "resp", None), "status", 0) or 0
            body = getattr(e, "content", b"") or b""
            if isinstance(body, str):
                body = body.encode()
            if b"quotaExceeded" in body:
                die("Daily API quota exceeded. Google resets it around midnight "
                    "Pacific time — re-run tomorrow and the export will resume "
                    "from scratch (already-written files stay on disk).")
            if status == 403 and (b"accessNotConfigured" in body or b"SERVICE_DISABLED" in body):
                die("YouTube Data API v3 is not enabled on your Google Cloud "
                    "project. See README.md, setup step 2.")
            transient = status in (500, 502, 503, 504) or b"rateLimitExceeded" in body
            if not transient or attempt == retries:
                raise
            eprint(f"  API hiccup (HTTP {status}); retrying in {delay}s…")
            time.sleep(delay)
            delay = min(delay * 2, 60)


def paginate(make_page, key):
    """Yield every item from a paginated list endpoint."""
    page_token = None
    while True:
        resp = api(make_page(page_token))
        yield from resp.get(key, [])
        page_token = resp.get("nextPageToken")
        if not page_token:
            return


# ------------------------------------------------------------------- auth

def get_credentials(args) -> Credentials:
    token = Path(args.token)
    creds = None
    if token.exists() and not args.reauth:
        try:
            creds = Credentials.from_authorized_user_file(str(token), SCOPES)
        except Exception:
            creds = None
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if creds and creds.valid:
            token.write_text(creds.to_json())  # persist the refreshed token
            return creds

    secrets = Path(args.client_secrets)
    if not secrets.exists():
        die(f"{secrets} not found.\n"
            "Do the one-time Google Cloud setup in README.md (5 minutes), download\n"
            "the OAuth desktop-client JSON and save it as client_secret.json in\n"
            "this directory (or pass --client-secrets PATH).")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
    creds = flow.run_local_server(port=args.port, open_browser=not args.no_browser)
    token.write_text(creds.to_json())
    eprint(f"Authorization saved to {token} — future runs will not need the browser.")
    return creds


# ------------------------------------------------------------------- api key

def resolve_api_key(args):
    """Return a Google API key string, or None. Never logs the key itself."""
    if args.api_key_file:
        p = Path(args.api_key_file)
        if not p.is_file():
            die(f"api-key file not found: {p}")
        key = p.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    else:
        key = os.environ.get("YT_API_KEY", "").strip() or None
        if not key and DEFAULT_ENV_FILE.is_file():
            for line in DEFAULT_ENV_FILE.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("YT_API_KEY=") and not line.startswith("#"):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not key:
        return None
    if not key.startswith("AIza"):
        die("the configured YT_API_KEY does not look like a Google API key "
            "(expected AIza…); refusing to send it to Google.")
    return key


# ------------------------------------------------------------------- fetch

def slim_item(item):
    """Keep the useful fields of a playlistItem."""
    sn = item.get("snippet", {})
    cd = item.get("contentDetails", {})
    video_id = (sn.get("resourceId", {}).get("videoId")
                or cd.get("videoId")
                or item.get("id", {}).get("videoId"))
    return {
        "position": sn.get("position"),
        "videoId": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}" if video_id else "",
        "title": sn.get("title"),
        "channel": sn.get("videoOwnerChannelTitle") or sn.get("channelTitle"),
        "addedAt": sn.get("publishedAt"),           # when added to the playlist
        "videoPublishedAt": cd.get("videoPublishedAt"),
    }


def fetch_items(yt, playlist_id, max_items=None):
    items = []
    for it in paginate(lambda pt: yt.playlistItems().list(
            part="snippet,contentDetails", playlistId=playlist_id,
            maxResults=PAGE_SIZE, pageToken=pt), "items"):
        items.append(slim_item(it))
        if max_items and len(items) >= max_items:
            break
    return items


def fetch_playlist_meta(yt, playlist_id):
    resp = api(yt.playlists().list(part="snippet,status,contentDetails",
                                    id=playlist_id, maxResults=1))
    items = resp.get("items", [])
    return items[0] if items else None


# ------------------------------------------------------------------- output

def slugify(text, maxlen=60):
    text = re.sub(r"[^\w\s-]", "", text or "", flags=re.UNICODE).strip().lower()
    text = re.sub(r"[\s_-]+", "-", text).strip("-")
    return text[:maxlen] or "untitled"


def write_items_csv(path: Path, items):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(items)


def write_summary_md(path: Path, master):
    ch = master["channel"]
    mode = ("channel — public data (API key)" if master.get("mode") == "channel"
            else "personal (OAuth)")
    lines = [
        f"# YouTube export — {ch['title']}",
        f"Exported {master['exportedAt']} — {mode}",
        "",
        "## Playlists",
        "",
        "| # | Playlist | Privacy | Videos exported |",
        "|---|----------|---------|-----------------|",
    ]
    for idx, pl in enumerate(master["playlists"], 1):
        lines.append(f"| {idx} | {pl['title']} | {pl['privacy']} | {len(pl.get('items', []))} |")
    if master.get("special"):
        lines += ["", "## Special playlists", ""]
        for entry in master["special"].values():
            note = f" — *{entry['note']}*" if entry["note"] else ""
            lines.append(f"- **{entry['label']}**: {len(entry['items'])} videos{note}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------- export

def channel_dict(ch):
    return {
        "id": ch["id"],
        "title": ch["snippet"]["title"],
        "since": ch["snippet"].get("publishedAt"),
        "relatedPlaylists": ch["contentDetails"].get("relatedPlaylists", {}),
    }


def fill_playlist_items(yt, args, outdir, playlists):
    total = len(playlists)
    for idx, pl in enumerate(playlists, 1):
        eprint(f"[{idx}/{total}] {pl['title']} ({pl.get('itemCount') or '?'} videos)…")
        items = [] if args.skip_items else fetch_items(yt, pl["id"], args.max_items)
        pl["items"] = items
        if not args.skip_items:
            write_items_csv(outdir / f"{idx:02d}-{slugify(pl['title'])}.csv", items)


def finalize(outdir: Path, master):
    with open(outdir / "playlists.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "title", "owner", "privacy", "itemCount",
                    "publishedAt", "description"])
        for pl in master["playlists"]:
            desc = " ".join((pl["description"] or "").split())
            w.writerow([pl["id"], pl["title"], pl.get("owner", ""),
                        pl["privacy"], pl["itemCount"], pl["publishedAt"], desc])

    (outdir / "export.json").write_text(
        json.dumps(master, ensure_ascii=False, indent=2), encoding="utf-8")
    write_summary_md(outdir / "summary.md", master)


def export_personal(yt, args, outdir: Path):
    resp = api(yt.channels().list(part="snippet,contentDetails,statistics", mine=True))
    if not resp.get("items"):
        die("This Google account has no YouTube channel.")
    channel = channel_dict(resp["items"][0])
    eprint(f"Signed in as: {channel['title']}")

    master = {
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "mode": "personal",
        "channel": channel,
        "playlists": [],
        "special": {},
    }

    # --- your playlists ---
    if not args.skip_playlists:
        eprint("Fetching your playlists…")
        seen = 0
        for pl in paginate(lambda pt: yt.playlists().list(
                part="snippet,status,contentDetails", mine=True,
                maxResults=PAGE_SIZE, pageToken=pt), "items"):
            seen += 1
            title = pl["snippet"]["title"]
            if args.playlists and not re.search(args.playlists, title, re.IGNORECASE):
                eprint(f"  skipping “{title}” (filtered by --playlists)")
                continue
            master["playlists"].append({
                "id": pl["id"],
                "title": title,
                "description": pl["snippet"].get("description", ""),
                "privacy": pl["status"].get("privacyStatus"),
                "itemCount": pl["contentDetails"].get("itemCount"),
                "publishedAt": pl["snippet"].get("publishedAt"),
            })
        eprint(f"{len(master['playlists'])} of {seen} playlist(s) will be exported.")

    # --- items per playlist ---
    fill_playlist_items(yt, args, outdir, master["playlists"])

    # --- special playlists: likes, watch later, liked music ---
    for pid, (fname, label) in SPECIALS.items():
        eprint(f"Fetching {label} ({pid})…")
        entry = {"id": pid, "label": label, "items": [], "note": None}
        try:
            meta = fetch_playlist_meta(yt, pid)
            if meta:
                entry["itemCount"] = meta["contentDetails"].get("itemCount")
            if not args.skip_items:
                entry["items"] = fetch_items(yt, pid, args.max_items)
        except HttpError as e:
            status = getattr(getattr(e, "resp", None), "status", 0) or 0
            body = getattr(e, "content", b"") or b""
            if isinstance(body, str):
                body = body.encode()
            if b"quotaExceeded" in body:
                die("Daily API quota exceeded mid-export; re-run tomorrow.")
            entry["note"] = f"API returned HTTP {status}; this playlist is not accessible."
        if pid == "WL" and not entry["items"] and not entry["note"]:
            entry["note"] = ("YouTube no longer returns Watch Later contents through the "
                             "official Data API. Use fetch_wl_ytdlp.sh on a machine where "
                             "you are logged into YouTube in a browser — see README.md.")
        if pid == "LM" and not entry["items"] and not entry["note"] and not args.skip_items:
            entry["note"] = "No liked-music playlist exists for this account."
        master["special"][fname] = entry
        if entry["items"]:
            write_items_csv(outdir / f"{fname}.csv", entry["items"])

    finalize(outdir, master)
    return master


def resolve_channel(yt, ident):
    ident = (ident or "").strip()
    if "/" in ident:  # accept full channel URLs
        ident = ident.rstrip("/").rsplit("/", 1)[-1]
    ident = ident.lstrip("@")
    for kw in ({"id": ident}, {"forHandle": ident}, {"forUsername": ident}):
        resp = api(yt.channels().list(part="snippet,contentDetails,statistics", **kw))
        if resp.get("items"):
            return resp["items"][0]
    die(f"channel not found: {ident!r} (tried id, @handle and username)")


def export_channel(yt, args, outdir: Path, ident):
    channel = channel_dict(resolve_channel(yt, ident))
    eprint(f"Channel: {channel['title']} ({channel['id']}) — public export")

    master = {
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "mode": "channel",
        "channel": channel,
        "playlists": [],
        "special": {},
    }

    if not args.skip_playlists:
        eprint("Fetching the channel's public playlists…")
        seen = 0
        for pl in paginate(lambda pt: yt.playlists().list(
                part="snippet,status,contentDetails", channelId=channel["id"],
                maxResults=PAGE_SIZE, pageToken=pt), "items"):
            seen += 1
            title = pl["snippet"]["title"]
            if args.playlists and not re.search(args.playlists, title, re.IGNORECASE):
                eprint(f"  skipping “{title}” (filtered by --playlists)")
                continue
            master["playlists"].append({
                "id": pl["id"],
                "title": title,
                "description": pl["snippet"].get("description", ""),
                "privacy": pl["status"].get("privacyStatus"),
                "itemCount": pl["contentDetails"].get("itemCount"),
                "publishedAt": pl["snippet"].get("publishedAt"),
            })
        eprint(f"{len(master['playlists'])} of {seen} public playlist(s) will be exported.")

    uploads = channel["relatedPlaylists"].get("uploads")
    if uploads:
        master["playlists"].append({
            "id": uploads, "title": "Uploads",
            "description": "The channel's uploads (special playlist)",
            "privacy": "public", "itemCount": None, "publishedAt": None,
        })

    fill_playlist_items(yt, args, outdir, master["playlists"])
    finalize(outdir, master)
    return master


def resolve_playlist_ident(ident):
    ident = (ident or "").strip()
    if "list=" in ident:  # accept full playlist URLs
        m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", ident)
        if m:
            ident = m.group(1)
    ident = ident.rstrip("/")
    if not ident:
        die("empty playlist id")
    return ident


def export_playlists(yt, args, outdir, idents):
    master = {
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "mode": "playlists",
        "channel": {"id": None, "title": "playlists by ID",
                    "since": None, "relatedPlaylists": {}},
        "playlists": [],
        "special": {},
    }
    for ident in idents:
        pid = resolve_playlist_ident(ident)
        eprint(f"Fetching playlist {pid}…")
        try:
            meta = fetch_playlist_meta(yt, pid)
        except HttpError as e:
            status = getattr(getattr(e, "resp", None), "status", 0) or 0
            eprint(f"  HTTP {status} — not visible with current credentials; skipped.")
            continue
        if not meta:
            eprint("  not visible with current credentials (private or deleted). "
                   "Private playlists are OAuth-only — see README.md.")
            continue
        sn = meta["snippet"]
        master["playlists"].append({
            "id": meta["id"],
            "title": sn.get("title"),
            "owner": sn.get("channelTitle"),
            "description": sn.get("description", ""),
            "privacy": meta["status"].get("privacyStatus"),
            "itemCount": meta["contentDetails"].get("itemCount"),
            "publishedAt": sn.get("publishedAt"),
        })
    if not master["playlists"]:
        die("none of the requested playlists are visible with the current credentials.")
    eprint(f"{len(master['playlists'])} playlist(s) visible and exportable.")
    fill_playlist_items(yt, args, outdir, master["playlists"])
    finalize(outdir, master)
    return master


# ------------------------------------------------------------------- main

def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Export your YouTube playlists, liked videos and watch later "
                    "to JSON/CSV/Markdown via the official YouTube Data API.")
    p.add_argument("--out", default="out",
                   help="output directory (default: ./out; each run lands in a "
                        "timestamped subfolder, with an 'latest' symlink)")
    p.add_argument("--client-secrets", default="client_secret.json",
                   help="OAuth desktop-client JSON from Google Cloud (default: client_secret.json)")
    p.add_argument("--token", default="token-youtube.json",
                   help="where to store the saved authorization (default: token.json)")
    p.add_argument("--port", type=int, default=0,
                   help="loopback port for the OAuth redirect (default: random; "
                        "use a fixed one with SSH port-forwarding, e.g. 8090)")
    p.add_argument("--no-browser", action="store_true",
                   help="do not try to open a browser; print the authorization URL instead")
    p.add_argument("--reauth", action="store_true",
                   help="ignore the saved token and authorize again")
    p.add_argument("--playlists", metavar="REGEX",
                   help="only export your playlists whose title matches (case-insensitive)")
    p.add_argument("--max-items", type=int, default=None,
                   help="cap the number of videos fetched per playlist (testing)")
    p.add_argument("--skip-items", action="store_true",
                   help="export playlist metadata only, no videos (fastest)")
    p.add_argument("--skip-playlists", action="store_true",
                   help="skip the channel's playlists; fetch only uploads "
                        "(with --channel) or likes/WL/LM (personal)")
    p.add_argument("--channel", metavar="HANDLE|ID|URL",
                   help="export this channel's PUBLIC playlists and uploads — "
                        "works with just an API key, no OAuth needed")
    p.add_argument("--playlist", action="append", metavar="ID|URL",
                   help="export this playlist by ID or URL (repeatable) — "
                        "public and unlisted need only the API key; "
                        "private playlists need OAuth")
    p.add_argument("--api-key-file", metavar="PATH",
                   help="file containing a Google API key (default: $YT_API_KEY "
                        "env var, then the YT_API_KEY line in ~/.dsh/.env)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    api_key = resolve_api_key(args)

    if args.playlist or args.channel:
        if api_key:
            yt = build("youtube", "v3", developerKey=api_key)
        else:
            yt = build("youtube", "v3", credentials=get_credentials(args))
    else:
        if api_key and not Path(args.client_secrets).exists() and not Path(args.token).exists():
            die("No OAuth credentials here, so your private data (likes, watch "
                "later, private playlists) is not reachable — and an API key "
                "can never read it; that's Google's design.\n"
                "The API key that IS configured reads public (and unlisted,\n"
                "by ID) data:\n"
                "  .venv/bin/python yt_export.py --channel <handle|id|URL>\n"
                "  .venv/bin/python yt_export.py --playlist <playlist-id|URL>\n"
                "For likes/private data, finish the OAuth setup in README.md.")
        yt = build("youtube", "v3", credentials=get_credentials(args))

    outroot = Path(args.out)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    outdir = outroot / stamp
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        # refresh the 'latest' convenience pointer
        latest = outroot / "latest"
        if latest.is_symlink() or latest.is_file():
            latest.unlink()
        latest.symlink_to(stamp, target_is_directory=True)
    except OSError:
        pass

    if args.playlist:
        master = export_playlists(yt, args, outdir, args.playlist)
    elif args.channel:
        master = export_channel(yt, args, outdir, args.channel)
    else:
        master = export_personal(yt, args, outdir)

    videos = sum(len(pl.get("items", [])) for pl in master["playlists"])
    eprint("")
    if master.get("mode") == "channel":
        eprint(f"✔ Channel export: {master['channel']['title']} — "
               f"{len(master['playlists'])} public playlists ({videos} videos)")
    elif master.get("mode") == "playlists":
        eprint(f"✔ Playlists by ID: {len(master['playlists'])} playlist(s) "
               f"({videos} videos)")
    else:
        liked = master["special"]["liked-videos"]
        wl = master["special"]["watch-later"]
        lm = master["special"]["liked-music"]
        eprint(f"✔ Playlists:   {len(master['playlists'])} ({videos} videos)")
        eprint(f"✔ Liked:       {len(liked['items'])} videos")
        eprint(f"• Watch later: {len(wl['items'])} videos"
               + (f" — {wl['note']}" if wl["note"] else ""))
        if lm["items"]:
            eprint(f"✔ Liked music: {len(lm['items'])} videos")
        elif lm["note"]:
            eprint(f"• Liked music: {lm['note']}")
    eprint(f"✔ Output:      {outdir.resolve()}")
    eprint(f"  Quota used this run ≈ {API_CALLS} of 10,000 daily units")


if __name__ == "__main__":
    main()
