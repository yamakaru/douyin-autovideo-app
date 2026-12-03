# Autovideo Douyin

Local-first workspace for researching Douyin video examples and adapting their broad creative structure into original Vietnamese content.

## Start

Requires Python 3.9+; no pip packages are needed.

```bash
python3 server.py
```

Open `http://localhost:4173` on the same computer, or set `AUTOVIDEO_PORT` to another port before starting. The server serves the interactive app and its same-origin API.

Do not open `static/index.html` directly as a file: the app needs `server.py` to serve its styles, scripts, and API routes. GitHub is used to store the source; GitHub Pages cannot run this Python backend. To make the complete app available at a permanent web URL, deploy this repository to a Python web host and keep it behind HTTPS and access control.

## Connect Treg

Use **Kết nối Treg** in the app and paste the Treg token there. The token is sent only to this workspace server, kept in process memory, never saved to disk or browser storage, and cleared when the server stops. Do not paste it into source code or chat.

The app calls:

- `POST /call/treg.douyin.search.videos` for keyword search (`q`, `limit`, `cursor`), with a per-request routed-cost ceiling of **$0.03**.
- `POST /call/treg.douyin.video.detail` for one selected video, capped at **$0.015**.
- `GET /call/tikhub.x.douyin-app-v3-fetch-video-high-quality-play-url` for the selected video, listed at **$0.005**.
- `GET /auth/me` for connection verification; it does not call a paid Douyin endpoint.

Every paid call requires a separate in-app confirmation. The actual cost, provider, and call ID are displayed when Treg returns them. Treg prices and routing can change; the UI sends route cost caps where supported.

Search results are filtered and ranked in the app using fields the provider returns. Date range, minimum views, and engagement are local filters; providers may omit some stats or post dates. Engagement rate is calculated as available likes + comments + shares + saves divided by views; rows with incomplete metrics should be treated as estimates.

## Projects and source files

Project notes are stored as JSON under `data/projects.json` with user-only file permissions. They include the selected source, transcript, hook analysis, rewritten script, subtitles, and voice notes. Treg credentials are not part of project files.

Video download is disabled until the user confirms they have rights to use that source. The app does not bypass login, CAPTCHA, DRM, or platform restrictions. If Treg's returned CDN host is not in the current allowlist, the app stops instead of fetching it.

## Scope

The Treg search, detail, and download workflow is integrated. The transcript, hook, rewritten script, subtitle, and voice areas are editable and saved locally; AI analysis, Kie, and ElevenLabs generation are not connected in this app build.
