#!/usr/bin/env python3
"""Autovideo Douyin workspace. Python stdlib only; Treg keys stay in process memory."""
from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = ROOT / "data"
PROJECTS_FILE = DATA / "projects.json"
TREG_BASE = "https://treg.to"
SEARCH_COST_CAP = "0.03"
DETAIL_COST_CAP = "0.015"
PLAY_URL_COST_CAP = "0.005"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_MEDIA_BYTES = 200 * 1024 * 1024
BLOTATO_BASE = "https://backend.blotato.com/v2"

_lock = threading.RLock()
_treg_token: str | None = None
_treg_identity: dict | None = None
_platform_settings = {
    "kie": {"api_key": None},
    "elevenlabs": {"api_key": None, "voice_id": "6Xq32rHt6oAu98TBDKfr"},
    "telegram": {"bot_token": None, "chat_id": None, "bot_username": None},
    "blotato": {"api_key": None},
}
_blotato_uploads: dict[str, dict] = {}
_blotato_media: dict[str, float] = {}


class ApiError(Exception):
    def __init__(self, status: int, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra or {}


class _NoTokenRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward the secret Treg header to a redirect target."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _MediaRedirect(urllib.request.HTTPRedirectHandler):
    """Allow only HTTPS redirects that stay on supported Douyin/CDN domains."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _allowed_media_url(newurl):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _request(url: str, *, method="GET", headers=None, body=None, timeout=20):
    headers = headers or {}
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoTokenRedirect() if any(k.lower() == "x-treg-token" for k in headers) else _MediaRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            payload = response.read(MAX_MEDIA_BYTES + 1)
            if len(payload) > MAX_MEDIA_BYTES:
                raise ApiError(413, "Tệp phản hồi vượt giới hạn 200 MB.")
            return response.status, dict(response.headers.items()), payload
    except urllib.error.HTTPError as exc:
        payload = exc.read(256 * 1024)
        try:
            error_body = json.loads(payload.decode("utf-8", "replace"))
        except Exception:
            error_body = {"detail": payload.decode("utf-8", "replace")[:1200]}
        message = error_body.get("detail") or error_body.get("message") or error_body.get("error") or f"Treg trả HTTP {exc.code}"
        raise ApiError(exc.code, str(message), {"treg_error": error_body}) from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ApiError(502, f"Không kết nối được Treg: {exc}") from None


def _read_json_response(url: str, *, method="GET", headers=None, body=None, timeout=20):
    status, response_headers, payload = _request(url, method=method, headers=headers, body=body, timeout=timeout)
    try:
        parsed = json.loads(payload.decode("utf-8")) if payload else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(502, "Treg trả dữ liệu không phải JSON hợp lệ.") from None
    return status, response_headers, parsed


def _token_snapshot():
    with _lock:
        return _treg_token, dict(_treg_identity or {})


def _settings_snapshot():
    token, identity = _token_snapshot()
    with _lock:
        return {
            "configured": {
                "treg": bool(token),
                "kie": bool(_platform_settings["kie"]["api_key"]),
                "elevenlabs": bool(_platform_settings["elevenlabs"]["api_key"]),
                "telegram": bool(_platform_settings["telegram"]["bot_token"] and _platform_settings["telegram"]["chat_id"]),
                "blotato": bool(_platform_settings["blotato"]["api_key"]),
            },
            "public": {
                "treg_identity": identity,
                "elevenlabs_voice_id": _platform_settings["elevenlabs"]["voice_id"],
                "telegram_chat_id": _platform_settings["telegram"]["chat_id"],
                "telegram_bot_username": _platform_settings["telegram"]["bot_username"],
            },
        }


def _blotato_request(path, *, method="GET", payload=None, api_key=None, raw_body=None, content_type="application/json"):
    with _lock:
        key = api_key or _platform_settings["blotato"]["api_key"]
    if not key:
        raise ApiError(401, "Hãy kết nối Blotato trong Cài đặt trước.")
    headers = {"blotato-api-key": key, "Accept": "application/json"}
    body = raw_body
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = _json_bytes(payload)
    elif raw_body is not None:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(BLOTATO_BASE + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            data = response.read(MAX_JSON_BYTES + 1)
            if len(data) > MAX_JSON_BYTES:
                raise ApiError(502, "Phản hồi Blotato quá lớn.")
            parsed = json.loads(data.decode("utf-8")) if data else {}
            return response.status, parsed
    except urllib.error.HTTPError as exc:
        # Do not forward provider response bodies; they can contain account details.
        if exc.code in (401, 403):
            message = "Blotato không chấp nhận API key hoặc quyền hiện tại không đủ."
        elif exc.code == 429:
            message = "Blotato đang giới hạn yêu cầu. Thử lại sau ít phút."
        else:
            message = f"Blotato trả lỗi HTTP {exc.code}. Kiểm tra loại nội dung và cấu hình kênh."
        raise ApiError(exc.code if exc.code < 500 else 502, message) from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        raise ApiError(502, "Không kết nối được Blotato hoặc phản hồi không hợp lệ.") from None


def _blotato_accounts():
    _, data = _blotato_request("/users/me/accounts")
    items = data.get("items", []) if isinstance(data, dict) else []
    safe = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("platform"):
            continue
        row = {k: str(item[k])[:200] for k in ("id", "platform", "fullname", "username") if item.get(k) is not None}
        if row["platform"] in ("facebook", "linkedin", "youtube", "slack", "discord", "googlebusiness"):
            try:
                _, subs = _blotato_request("/users/me/accounts/" + urllib.parse.quote(row["id"], safe="") + "/subaccounts")
                row["destinations"] = [{k: str(s[k])[:200] for k in ("id", "name") if s.get(k) is not None} for s in (subs.get("items", []) if isinstance(subs, dict) else []) if isinstance(s, dict) and s.get("id")]
            except ApiError:
                row["destinations"] = []
        safe.append(row)
    return safe


def _verify_elevenlabs_key(api_key):
    try:
        status, _, _ = _read_json_response(
            "https://api.elevenlabs.io/v1/user",
            headers={"xi-api-key": api_key, "Accept": "application/json"},
            timeout=15,
        )
    except ApiError as exc:
        if exc.status in (401, 403):
            raise ApiError(401, "ElevenLabs không chấp nhận API key này.") from None
        raise ApiError(502, "Không xác minh được ElevenLabs lúc này; kiểm tra mạng hoặc thử lại.") from None
    if status != 200:
        raise ApiError(401, "ElevenLabs không xác thực được API key.")


def _verify_telegram_token(bot_token):
    if not re.fullmatch(r"[0-9]{5,15}:[A-Za-z0-9_-]{20,}", bot_token):
        raise ApiError(400, "Bot token Telegram không đúng định dạng.")
    try:
        status, _, payload = _read_json_response(
            f"https://api.telegram.org/bot{bot_token}/getMe", timeout=15
        )
    except ApiError as exc:
        if exc.status in (401, 403):
            raise ApiError(401, "Telegram không chấp nhận bot token này.") from None
        raise ApiError(502, "Không xác minh được Telegram lúc này; kiểm tra mạng hoặc thử lại.") from None
    if status != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
        raise ApiError(401, "Telegram không xác thực được bot token.")
    result = payload.get("result") or {}
    username = result.get("username") if isinstance(result, dict) else None
    return str(username)[:64] if isinstance(username, str) else None


def _treg_call(endpoint: str, *, method="POST", data=None, query=None, max_cost=None):
    token, _ = _token_snapshot()
    if not token:
        raise ApiError(401, "Anh cần kết nối Treg trước.")
    headers = {"X-Treg-Token": token, "Accept": "application/json"}
    url = f"{TREG_BASE}/call/{endpoint}"
    if max_cost:
        headers["X-Treg-Route-Max-Cost"] = max_cost
    if method == "POST":
        headers["Content-Type"] = "application/json"
        body = _json_bytes(data or {})
    else:
        body = None
        url += "?" + urllib.parse.urlencode(query or {})
    status, response_headers, result = _read_json_response(url, method=method, headers=headers, body=body, timeout=35)
    return {
        "status": status,
        "data": result,
        "usage": {
            "cost_usd": _header_cost(response_headers),
            "call_id": _header_value(response_headers, "X-Treg-Call-Id"),
            "served_by": _header_value(response_headers, "X-Treg-Served-By"),
            "cache": _header_value(response_headers, "X-Treg-Cache"),
        },
    }


def _header_value(headers, key):
    return next((v for k, v in headers.items() if k.lower() == key.lower()), None)


def _header_cost(headers):
    value = _header_value(headers, "X-Treg-Cost-Micro")
    if value is None:
        return None
    try:
        return int(value) / 1_000_000
    except (TypeError, ValueError):
        return None


def _load_projects():
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        if not PROJECTS_FILE.exists():
            return []
        try:
            value = json.loads(PROJECTS_FILE.read_text("utf-8"))
            return value if isinstance(value, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def _save_projects(projects):
    DATA.mkdir(parents=True, exist_ok=True)
    temp = PROJECTS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(projects, ensure_ascii=False, indent=2), "utf-8")
    os.chmod(temp, 0o600)
    temp.replace(PROJECTS_FILE)


def _find_video_url(value):
    """Find a likely video URL in a provider-native response without following it yet."""
    if isinstance(value, dict):
        for key in ("play_url", "download_url", "video_url", "playUrl", "downloadUrl", "play_addr", "playAddr", "download_addr"):
            candidate = value.get(key)
            if isinstance(candidate, dict):
                candidate = candidate.get("url_list", [None])[0] if candidate.get("url_list") else candidate.get("url") or candidate.get("uri")
            elif isinstance(candidate, list):
                candidate = candidate[0] if candidate else None
            if isinstance(candidate, str) and candidate.startswith("https://") and any(x in candidate.lower() for x in (".mp4", "video", "bytecdn", "ibytedtos", "aweme", "snssdk")):
                return candidate
        for child in value.values():
            found = _find_video_url(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_video_url(child)
            if found:
                return found
    return None


def _allowed_media_url(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower().rstrip(".")
    allowed = ("douyinvod.com", "bytecdn.cn", "bytecdn.com", "ibytedtos.com", "snssdk.com", "tiktokcdn.com", "tiktokv.com", "byteoversea.com", "volces.com")
    return any(host == domain or host.endswith("." + domain) for domain in allowed)


class Handler(BaseHTTPRequestHandler):
    server_version = "AutovideoPreview/1.0"

    def log_message(self, fmt, *args):
        # Never log request bodies or authorization headers.
        print("[autovideo] " + (fmt % args))

    def _headers(self, content_type="application/json; charset=utf-8", length=None):
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' https: data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if length is not None:
            self.send_header("Content-Length", str(length))

    def _send_json(self, status, value):
        payload = _json_bytes(value)
        self.send_response(status)
        self._headers(length=len(payload))
        self.end_headers()
        self.wfile.write(payload)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "Content-Length không hợp lệ.") from None
        if length < 0 or length > MAX_JSON_BYTES:
            raise ApiError(413, "Yêu cầu quá lớn.")
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "JSON không hợp lệ.") from None
        if not isinstance(value, dict):
            raise ApiError(400, "Body phải là object JSON.")
        return value

    def _same_origin(self):
        origin = self.headers.get("Origin")
        if not origin:
            return
        host = self.headers.get("Host", "")
        parsed = urllib.parse.urlparse(origin)
        if parsed.netloc != host:
            raise ApiError(403, "Yêu cầu khác nguồn bị từ chối.")

    def _api(self, route):
        global _treg_token, _treg_identity
        if route == "/api/status":
            token, identity = _token_snapshot()
            return self._send_json(200, {"connected": bool(token), "identity": identity if token else None})

        if route == "/api/settings" and self.command == "GET":
            return self._send_json(200, _settings_snapshot())

        settings_match = re.fullmatch(r"/api/settings/(treg|kie|elevenlabs|telegram|blotato)", route)
        if settings_match:
            self._same_origin()
            service = settings_match.group(1)
            if self.command == "DELETE":
                with _lock:
                    if service == "treg":
                        _treg_token, _treg_identity = None, None
                    elif service == "kie":
                        _platform_settings["kie"]["api_key"] = None
                    elif service == "elevenlabs":
                        _platform_settings["elevenlabs"]["api_key"] = None
                        _platform_settings["elevenlabs"]["voice_id"] = "6Xq32rHt6oAu98TBDKfr"
                    else:
                        if service == "telegram":
                            _platform_settings["telegram"] = {"bot_token": None, "chat_id": None, "bot_username": None}
                        else:
                            _platform_settings["blotato"]["api_key"] = None
                            _blotato_uploads.clear()
                            _blotato_media.clear()
                return self._send_json(200, _settings_snapshot())
            if self.command != "POST":
                raise ApiError(405, "Phương thức này không được hỗ trợ.")

            payload = self._body()
            if service == "treg":
                token = str(payload.get("token", "")).strip()
                if len(token) < 12:
                    raise ApiError(400, "Treg token có vẻ quá ngắn; kiểm tra lại token rồi thử lại.")
                try:
                    status, _, identity = _read_json_response(
                        f"{TREG_BASE}/auth/me",
                        headers={"X-Treg-Token": token, "Accept": "application/json"},
                        timeout=15,
                    )
                except ApiError:
                    raise ApiError(401, "Treg chưa xác thực được token.") from None
                if status != 200:
                    raise ApiError(401, "Treg chưa xác thực được token.")
                if not isinstance(identity, dict):
                    identity = {}
                safe_identity = {k: identity[k] for k in ("email", "name", "org", "team", "role") if isinstance(identity.get(k), (str, int, float))}
                with _lock:
                    _treg_token, _treg_identity = token, safe_identity
                return self._send_json(200, {"saved": True, "message": "Treg đã xác thực và kết nối.", **_settings_snapshot()})

            if service == "kie":
                api_key = str(payload.get("api_key", "")).strip()
                if len(api_key) < 12:
                    raise ApiError(400, "Kie API key có vẻ quá ngắn.")
                with _lock:
                    _platform_settings["kie"]["api_key"] = api_key
                return self._send_json(200, {"saved": True, "message": "Đã lưu key trong RAM; Kie sẽ được xác thực khi tính năng AI được tích hợp.", **_settings_snapshot()})

            if service == "blotato":
                api_key = str(payload.get("api_key", "")).strip()
                if len(api_key) < 12:
                    raise ApiError(400, "Blotato API key có vẻ quá ngắn.")
                # Verify the key and only store it after the accounts endpoint succeeds.
                _, data = _blotato_request("/users/me/accounts", api_key=api_key)
                if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
                    raise ApiError(502, "Blotato trả danh sách kênh không đúng định dạng.")
                with _lock:
                    _platform_settings["blotato"]["api_key"] = api_key
                return self._send_json(200, {"saved": True, "message": "Đã xác thực Blotato. Khóa chỉ được giữ trong RAM.", "accounts": _blotato_accounts(), **_settings_snapshot()})

            if service == "elevenlabs":
                api_key = str(payload.get("api_key", "")).strip()
                voice_id = str(payload.get("voice_id", "")).strip()[:120]
                if api_key:
                    if len(api_key) < 12:
                        raise ApiError(400, "ElevenLabs API key có vẻ quá ngắn.")
                    _verify_elevenlabs_key(api_key)
                with _lock:
                    if api_key:
                        _platform_settings["elevenlabs"]["api_key"] = api_key
                    if voice_id:
                        _platform_settings["elevenlabs"]["voice_id"] = voice_id
                    configured = bool(_platform_settings["elevenlabs"]["api_key"])
                if not api_key and not voice_id:
                    raise ApiError(400, "Nhập API key mới hoặc cập nhật Voice ID.")
                message = "ElevenLabs đã xác thực và lưu trong RAM." if api_key else "Đã cập nhật Voice ID."
                return self._send_json(200, {"saved": True, "message": message, "api_key_configured": configured, **_settings_snapshot()})

            bot_token = str(payload.get("bot_token", "")).strip()
            chat_id = str(payload.get("chat_id", "")).strip()
            if bot_token:
                bot_username = _verify_telegram_token(bot_token)
            else:
                bot_username = None
            if chat_id and not re.fullmatch(r"-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31}", chat_id):
                raise ApiError(400, "Chat ID Telegram không đúng định dạng.")
            if not bot_token and not chat_id:
                raise ApiError(400, "Nhập bot token mới hoặc Chat ID cần cập nhật.")
            with _lock:
                if bot_token:
                    _platform_settings["telegram"]["bot_token"] = bot_token
                    _platform_settings["telegram"]["bot_username"] = bot_username
                if chat_id:
                    _platform_settings["telegram"]["chat_id"] = chat_id
            return self._send_json(200, {"saved": True, "message": "Đã xác thực và lưu Telegram trong RAM." if bot_token else "Đã cập nhật Chat ID.", **_settings_snapshot()})

        if route == "/api/connect":
            self._same_origin()
            payload = self._body()
            token = str(payload.get("token", "")).strip()
            if len(token) < 12:
                raise ApiError(400, "Treg token có vẻ quá ngắn; kiểm tra lại token rồi thử lại.")
            status, headers, identity = _read_json_response(
                f"{TREG_BASE}/auth/me", headers={"X-Treg-Token": token, "Accept": "application/json"}, timeout=15
            )
            if status != 200:
                raise ApiError(401, "Treg chưa xác thực được token.")
            if not isinstance(identity, dict):
                identity = {}
            safe_identity = {k: identity[k] for k in ("email", "name", "org", "team", "role") if isinstance(identity.get(k), (str, int, float))}
            with _lock:
                _treg_token, _treg_identity = token, safe_identity
            return self._send_json(200, {"connected": True, "identity": safe_identity})

        if route == "/api/disconnect":
            self._same_origin()
            with _lock:
                _treg_token, _treg_identity = None, None
            return self._send_json(200, {"connected": False})

        if route == "/api/blotato/accounts" and self.command == "GET":
            return self._send_json(200, {"accounts": _blotato_accounts()})

        if route == "/api/blotato/upload-session" and self.command == "POST":
            self._same_origin()
            payload = self._body()
            filename = re.sub(r"[^A-Za-z0-9._-]", "_", str(payload.get("filename", "video.mp4")))[:120]
            if not filename.lower().endswith((".mp4", ".mov", ".webm")):
                raise ApiError(400, "Chọn video MP4, MOV hoặc WEBM.")
            _, data = _blotato_request("/media/uploads", method="POST", payload={"filename": filename})
            signed = data.get("presignedUrl") if isinstance(data, dict) else None
            public = data.get("publicUrl") if isinstance(data, dict) else None
            if not isinstance(signed, str) or not signed.startswith("https://") or not isinstance(public, str) or not public.startswith("https://"):
                raise ApiError(502, "Blotato không trả URL tải media hợp lệ.")
            upload_id = str(uuid.uuid4())
            with _lock:
                now = time.time()
                for old_id in [k for k, v in _blotato_uploads.items() if now - v["created"] > 900]:
                    _blotato_uploads.pop(old_id, None)
                _blotato_uploads[upload_id] = {"signed": signed, "public": public, "filename": filename, "created": now}
            return self._send_json(200, {"upload_id": upload_id})

        upload_match = re.fullmatch(r"/api/blotato/upload/([0-9a-f-]{36})", route)
        if upload_match and self.command == "PUT":
            self._same_origin()
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ApiError(400, "Kích thước video không hợp lệ.") from None
            if length <= 0 or length > MAX_MEDIA_BYTES:
                raise ApiError(413, "Video phải nhỏ hơn 200 MB.")
            with _lock:
                session = _blotato_uploads.pop(upload_match.group(1), None)
            if not session:
                raise ApiError(404, "Phiên tải đã hết hạn. Bắt đầu tải lại video.")
            media = self.rfile.read(length)
            content_type = self.headers.get("Content-Type", "video/mp4").split(";", 1)[0]
            req = urllib.request.Request(session["signed"], data=media, headers={"Content-Type": content_type}, method="PUT")
            try:
                with urllib.request.urlopen(req, timeout=180) as response:
                    if response.status not in (200, 201, 204):
                        raise ApiError(502, "Không tải video lên kho media Blotato được.")
            except (urllib.error.URLError, TimeoutError, urllib.error.HTTPError):
                raise ApiError(502, "Tải video lên Blotato thất bại. Kiểm tra dung lượng hoặc thử lại.") from None
            with _lock:
                now = time.time()
                _blotato_media[session["public"]] = now
                for old_url, created in list(_blotato_media.items()):
                    if now - created > 24 * 3600:
                        _blotato_media.pop(old_url, None)
            return self._send_json(200, {"media_url": session["public"], "filename": session["filename"]})

        if route == "/api/blotato/publish" and self.command == "POST":
            self._same_origin()
            payload = self._body()
            account_id = str(payload.get("account_id", ""))
            media_url = str(payload.get("media_url", ""))
            platform = str(payload.get("platform", ""))
            caption = str(payload.get("caption", "")).strip()[:5000]
            hashtags = str(payload.get("hashtags", "")).strip()[:1000]
            if not account_id or not caption or not media_url.startswith("https://"):
                raise ApiError(400, "Thiếu kênh, caption hoặc video đã tải lên.")
            with _lock:
                media_created = _blotato_media.get(media_url)
            if media_created is None or time.time() - media_created > 24 * 3600:
                raise ApiError(400, "Video chưa được tải lên qua phiên của app hoặc phiên đã hết hạn. Tải lại video trước khi đăng.")
            accounts = _blotato_accounts()
            account = next((a for a in accounts if a["id"] == account_id and a["platform"] == platform), None)
            if not account:
                raise ApiError(400, "Kênh không còn trong danh sách Blotato. Hãy tải mới danh sách.")
            text = caption + ("\n\n" + hashtags if hashtags else "")
            target = {"targetType": platform}
            target_fields = payload.get("target", {})
            if not isinstance(target_fields, dict):
                target_fields = {}
            if platform == "facebook":
                page_id = str(target_fields.get("pageId", ""))
                if not page_id or page_id not in {d.get("id") for d in account.get("destinations", [])}:
                    raise ApiError(400, "Chọn Facebook Page đích.")
                target["pageId"] = page_id
            if platform == "tiktok":
                target.update({"privacyLevel": str(target_fields.get("privacyLevel", "PUBLIC_TO_EVERYONE")), "disabledComments": False, "disabledDuet": False, "disabledStitch": False, "isBrandedContent": False, "isYourBrand": False, "isAiGenerated": bool(target_fields.get("isAiGenerated", True))})
            if platform == "youtube":
                target.update({"title": str(target_fields.get("title") or payload.get("title") or "Video mới")[:100], "privacyStatus": str(target_fields.get("privacyStatus", "PUBLIC")), "shouldNotifySubscribers": False})
            post = {"accountId": account_id, "content": {"text": text, "mediaUrls": [media_url], "platform": platform}, "target": target}
            _, result = _blotato_request("/posts", method="POST", payload={"post": post})
            submission_id = result.get("postSubmissionId") if isinstance(result, dict) else None
            if not submission_id:
                raise ApiError(502, "Blotato không trả mã nhận bài đăng.")
            return self._send_json(200, {"post_submission_id": str(submission_id), "account": account})

        post_match = re.fullmatch(r"/api/blotato/posts/([A-Za-z0-9_-]+)", route)
        if post_match and self.command == "GET":
            _, result = _blotato_request("/posts/" + urllib.parse.quote(post_match.group(1), safe=""))
            return self._send_json(200, {"post": result})

        if route == "/api/search":
            self._same_origin()
            payload = self._body()
            query = str(payload.get("query", "")).strip()
            if not query:
                raise ApiError(400, "Nhập từ khóa Douyin cần tìm.")
            limit = max(1, min(20, int(payload.get("limit", 10))))
            data = {"q": query, "limit": limit}
            cursor = payload.get("cursor")
            if cursor:
                data["cursor"] = str(cursor)
            result = _treg_call("treg.douyin.search.videos", method="POST", data=data, max_cost=SEARCH_COST_CAP)
            output = result["data"].get("output", result["data"]) if isinstance(result["data"], dict) else result["data"]
            videos = output.get("videos", []) if isinstance(output, dict) else []
            return self._send_json(200, {"videos": videos if isinstance(videos, list) else [], "output": output, "usage": result["usage"], "next_cursor": output.get("next_cursor") if isinstance(output, dict) else None})

        if route == "/api/detail":
            self._same_origin()
            payload = self._body()
            video_id = str(payload.get("video_id", "")).strip()
            share_url = str(payload.get("url", "")).strip()
            if not video_id and not share_url:
                raise ApiError(400, "Thiếu video ID hoặc link Douyin.")
            identity = {"url": share_url} if share_url else {"video_id": video_id}
            result = _treg_call("treg.douyin.video.detail", method="POST", data=identity, max_cost=DETAIL_COST_CAP)
            return self._send_json(200, {"data": result["data"], "usage": result["usage"]})

        if route == "/api/download":
            self._same_origin()
            payload = self._body()
            if payload.get("rights_confirmed") is not True:
                raise ApiError(403, "Xác nhận quyền sử dụng video nguồn trước khi tải.")
            video_id = str(payload.get("video_id", "")).strip()
            share_url = str(payload.get("url", "")).strip()
            if not video_id and not share_url:
                raise ApiError(400, "Thiếu video ID hoặc link Douyin.")
            query = {"region": "CN"}
            query["aweme_id" if video_id else "share_url"] = video_id or share_url
            result = _treg_call("tikhub.x.douyin-app-v3-fetch-video-high-quality-play-url", method="GET", query=query, max_cost=PLAY_URL_COST_CAP)
            video_url = _find_video_url(result["data"])
            if not video_url or not _allowed_media_url(video_url):
                raise ApiError(502, "Không tìm thấy URL video tải được từ phản hồi Treg. Có thể provider trả cấu trúc mới hoặc URL ngoài danh sách hỗ trợ.", {"usage": result["usage"]})
            status, headers, media = _request(video_url, headers={"User-Agent": "Mozilla/5.0 Autovideo/1.0", "Accept": "video/*,*/*;q=0.8"}, timeout=50)
            if not media:
                raise ApiError(502, "Nguồn trả tệp rỗng.", {"usage": result["usage"]})
            filename = (re.sub(r"[^A-Za-z0-9_-]", "", video_id) or "douyin-video") + ".mp4"
            self.send_response(200)
            self._headers("video/mp4", len(media))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Treg-Call-Id", str(result["usage"].get("call_id") or ""))
            self.send_header("X-Treg-Cost-Usd", str(result["usage"].get("cost_usd") or ""))
            self.end_headers()
            self.wfile.write(media)
            return

        if route == "/api/projects":
            if self.command == "GET":
                return self._send_json(200, {"projects": _load_projects()})
            self._same_origin()
            payload = self._body()
            project_id = str(payload.get("id") or uuid.uuid4())
            projects = _load_projects()
            existing = next((i for i, p in enumerate(projects) if p.get("id") == project_id), None)
            project = {
                "id": project_id,
                "updated_at": int(time.time()),
                "source": payload.get("source", {}),
                "channel": str(payload.get("channel", "Bếp Nhà Diễm"))[:80],
                "status": str(payload.get("status", "selected"))[:32],
                "transcript": str(payload.get("transcript", ""))[:50000],
                "hook_analysis": str(payload.get("hook_analysis", ""))[:10000],
                "rewritten_script": str(payload.get("rewritten_script", ""))[:30000],
                "subtitle_text": str(payload.get("subtitle_text", ""))[:30000],
                "voice_notes": str(payload.get("voice_notes", ""))[:10000],
                "rights_confirmed": bool(payload.get("rights_confirmed", False)),
            }
            if existing is None:
                projects.insert(0, project)
            else:
                projects[existing] = project
            _save_projects(projects[:100])
            return self._send_json(200, {"project": project})

        match = re.fullmatch(r"/api/projects/([0-9a-f-]{36})", route)
        if match and self.command == "DELETE":
            self._same_origin()
            project_id = match.group(1)
            projects = [p for p in _load_projects() if p.get("id") != project_id]
            _save_projects(projects)
            return self._send_json(200, {"deleted": True})

        raise ApiError(404, "Không tìm thấy API endpoint.")

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/"):
            try:
                return self._api(path)
            except ApiError as exc:
                return self._send_json(exc.status, {"error": exc.message, **exc.extra})
            except Exception as exc:
                return self._send_json(500, {"error": f"Lỗi nội bộ: {type(exc).__name__}"})
        file_path = STATIC / ("index.html" if path == "/" else path.lstrip("/"))
        try:
            file_path = file_path.resolve(strict=True)
            if not file_path.is_relative_to(STATIC.resolve()) or not file_path.is_file():
                raise FileNotFoundError
            content = file_path.read_bytes()
        except (OSError, ValueError):
            return self._send_json(404, {"error": "Không tìm thấy trang."})
        self.send_response(200)
        self._headers(mimetypes.guess_type(file_path.name)[0] or "application/octet-stream", len(content))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            return self._api(path)
        except ApiError as exc:
            return self._send_json(exc.status, {"error": exc.message, **exc.extra})
        except (ValueError, TypeError):
            return self._send_json(400, {"error": "Giá trị trong yêu cầu không hợp lệ."})
        except Exception as exc:
            return self._send_json(500, {"error": f"Lỗi nội bộ: {type(exc).__name__}"})

    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            return self._api(path)
        except ApiError as exc:
            return self._send_json(exc.status, {"error": exc.message, **exc.extra})

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            return self._api(path)
        except ApiError as exc:
            return self._send_json(exc.status, {"error": exc.message, **exc.extra})
        except Exception as exc:
            return self._send_json(500, {"error": f"Lỗi nội bộ: {type(exc).__name__}"})


def main():
    global _treg_token, _treg_identity
    host = os.environ.get("AUTOVIDEO_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("AUTOVIDEO_PORT", "4173")))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Autovideo Douyin đang chạy tại http://{host}:{port}")
    print("Treg token chỉ được giữ trong RAM của tiến trình; nhấn Ctrl+C để dừng và xóa token khỏi RAM.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with _lock:
            _treg_token, _treg_identity = None, None
        server.server_close()


if __name__ == "__main__":
    main()
