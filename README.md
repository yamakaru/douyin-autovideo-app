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

Use **Cài đặt kết nối** to configure Treg, Kie.ai, ElevenLabs, and Telegram. Secret values are sent only to this server, held in process memory, never returned to the browser or written to disk, and cleared when the server stops. Re-enter them after a restart. Do not paste them into source code or chat.

Treg, ElevenLabs, and Telegram credentials are checked without sending paid generation requests: Treg uses `/auth/me`, ElevenLabs uses `/v1/user`, and Telegram uses `getMe` (no message is sent). Kie.ai is saved in RAM but is not validated until its specific model endpoints are integrated. Voice ID and Telegram chat ID are non-secret settings; the default voice ID is Trâm (`6Xq32rHt6oAu98TBDKfr`).

**Before exposing this app on the public Internet, protect its Caddy route with HTTP Basic Auth and HTTPS.** The app has no built-in user accounts; its key-management endpoints are intended to sit behind Caddy authentication. Never put a Caddy password, API key, or bot token in this repository.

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

## Blotato publishing

Use **Cài đặt kết nối** to verify a Blotato API key and list connected accounts. The **Đăng video** view uploads a completed video through a temporary signed URL, lets the user choose an account and edit a caption and hashtags, then requires a final confirmation before submitting an immediate post. Facebook Page destinations are loaded from connected subaccounts. TikTok visibility and AI-generated labeling are editable. YouTube submissions default to public and the confirmation says so. The key and signed upload URLs remain in process memory only.

Caption and hashtag suggestions are generated from saved project text and topic heuristics; they do not use live trend data from social platforms. Review and edit before publishing. Creating a Blotato API key may start a paid plan according to Blotato's documentation.

## Scope

The Treg search, detail, and download workflow and Blotato account listing / video publishing are integrated. Connection settings are available for Treg, Kie.ai, ElevenLabs, Telegram, and Blotato. The transcript, hook, rewritten script, subtitle, and voice areas are editable and saved locally; Gemini/Kie analysis, AI image/video generation, ElevenLabs voice generation, and Telegram delivery are not connected in this app build.
