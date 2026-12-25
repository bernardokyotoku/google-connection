# google-connection

**One OAuth app for your whole Google account — one small read-only tool per
service.** A single Google Cloud OAuth client ("google-connection", desktop
type) authorizes narrow, per-service tokens on your own machine; each tool
talks directly to the official Google API and writes only local files.

Current services:

| Service | Tool | Scope | Token file |
|---------|------|-------|------------|
| YouTube | `yt_export.py` — playlists, liked videos, watch-later status, any channel's public side | `youtube.readonly` | `token-youtube.json` |
| Gmail | `gmail_tool.py` — read, search, trash (recoverable), archive, mark-read, bulk actions | `gmail.modify` | `token-gmail.json` |

Also includes an **API-key mode** for public YouTube data (`--channel`,
`--playlist` — key picked up from `$YT_API_KEY` or `~/.dsh/.env`, never
printed), and a yt-dlp fallback for Watch Later (`fetch_wl_ytdlp.sh`).

## One-time Google Cloud setup (~10 minutes)

1. Create a project at the Google Cloud Console and enable **YouTube Data
   API v3** and **Gmail API** under *APIs & Services → Library* (enable
   other APIs as you add services).
2. Configure the **OAuth consent screen** (External), add yourself as a test
   user, fill the branding fields (home page, privacy policy, terms), then
   **Publish app** — publishing makes refresh tokens permanent; unverified
   personal apps just show a bypassable warning.
3. Create an OAuth client of type **Desktop app** (loopback redirects work
   on any port with no registration) and save the JSON as
   `client_secret.json` in this directory.

## One-time consent per service (paste-back flow, headless-friendly)

```bash
./setup.sh                                        # once: venv + deps
.venv/bin/python authorize_paste.py start --service gmail
# open the printed URL on any device → Advanced → Go to google-connection
# → Allow → browser lands on a dead localhost:<port> page (expected)
.venv/bin/python authorize_paste.py finish --service gmail '<FULL address-bar URL>'
```

Each service consents separately and stores its own narrowly-scoped token —
a YouTube token can never read mail; a Gmail token can never touch
playlists. Revoking the app on your Google Account permissions page kills
everything at once (it's one app).

## YouTube exporter

```bash
.venv/bin/python yt_export.py                       # your account (OAuth)
.venv/bin/python yt_export.py --channel @somebody    # public side of any channel (API key)
.venv/bin/python yt_export.py --playlist PLxxxx URL # specific playlists, incl. unlisted
.venv/bin/python yt_export.py --skip-items           # metadata only, seconds
.venv/bin/python yt_export.py --playlists 'music'    # regex filter
```

Each run writes `out/<timestamp>/` (plus an `out/latest` symlink):
`export.json`, `playlists.csv`, one CSV per playlist, `liked-videos.csv`,
`liked-music.csv`, `summary.md`. Liked videos, Watch Later status and
private playlists are personal data — OAuth only; **no API key
configuration can ever reach them** (a key has no user identity). Watch
Later contents stopped being served by the Data API; use
`fetch_wl_ytdlp.sh` on a machine with a logged-in browser.

## Gmail tool

```bash
.venv/bin/python gmail_tool.py recent 15
.venv/bin/python gmail_tool.py unread
.venv/bin/python gmail_tool.py search "from:bank newer_than:30d has:attachment"
.venv/bin/python gmail_tool.py read <MESSAGE_ID>
.venv/bin/python gmail_tool.py labels
.venv/bin/python gmail_tool.py trash <MESSAGE_ID>      # recoverable for 30 days
.venv/bin/python gmail_tool.py bulk --query "category:promotions older_than:180d" --action trash
```

`bulk` dry-runs by default (count + sample only) and changes nothing
without `--yes`. Scope is `gmail.modify`: read, trash, archive, labels,
mark read/unread — **no permanent delete**; everything stays recoverable
in the trash for 30 days until Gmail purges it.

## Adding more services

Same two steps each: enable the API in the console, then one consent:

```bash
.venv/bin/python authorize_paste.py start --service calendar \
    --scope https://www.googleapis.com/auth/calendar.readonly --port 8097
```

…then add a small reader tool and an entry in `SERVICES`.

## Quota

YouTube Data API: 10,000 units/day free; each call here costs 1 unit and
fetches up to 50 items (a full personal export is typically <100 units).
Gmail API: far more generous. Each yt_export run prints its own usage.

## Files

- `yt_export.py` — YouTube exporter
- `gmail_tool.py` — Gmail reader + trash/archive/labels (dry-run-first bulk)
- `authorize_paste.py` — per-service consent (paste-back flow)
- `fetch_wl_ytdlp.sh` — Watch Later fallback via yt-dlp + browser cookies
- `setup.sh`, `requirements.txt` — environment
- `privacy.md`, `terms.md`, `LICENSE` — the public policy pages

`client_secret.json` and `token-*.json` are **secrets**; `.gitignore`
keeps them out of git. Exported data lives only under `out/`, also
gitignored.
