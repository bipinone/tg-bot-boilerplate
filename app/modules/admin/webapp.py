"""SaaS Admin WebApp Mini App API & Telegram initData HMAC-SHA256 authentication."""

import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl

from aiohttp import web

from app.config import config
from app.database.session import DatabaseSession
from app.modules.i18n.service import i18n

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"

DEFAULT_SAAS_SETTINGS: Dict[str, str] = {
    "maintenance_mode": "false",
    "rate_limit_seconds": "1.0",
    "force_sub_enabled": "false",
    "force_sub_channel": "",
    "ai_enabled": "true",
    "ai_provider": "openai",
    "ai_api_key": "",
    "ai_model": "gpt-4o-mini",
    "ai_base_url": "https://api.openai.com/v1",
    "ai_system_prompt": "You are a helpful, concise AI assistant inside a Telegram Bot.",
    "referrals_enabled": "true",
    "referral_bonus_points": "10",
    "payments_enabled": "true",
    "stars_vip_price": "100",
    "vip_duration_days": "30",
    "support_enabled": "true",
    "groups_enabled": "true",
    "log_chat_id": "",
}


def verify_telegram_init_data(init_data: str, bot_token: str, max_age_seconds: int = 86400) -> Optional[Dict[str, Any]]:
    """Verify Telegram WebApp initData HMAC-SHA256 signature and return parsed user dict."""
    if not init_data or not bot_token:
        return None

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    auth_date_str = pairs.get("auth_date", "0")
    if auth_date_str.isdigit() and max_age_seconds > 0:
        if time.time() - int(auth_date_str) > max_age_seconds:
            return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    user_raw = pairs.get("user")
    if not user_raw:
        return None
    try:
        return json.loads(user_raw)
    except Exception:
        return None


class AdminWebApp:
    """Mounts the SaaS Admin Mini App UI and authenticated JSON API onto an aiohttp web.Application."""

    def __init__(self, db: DatabaseSession, bot: Optional[Any] = None, start_time: Optional[float] = None):
        self.db = db
        self.bot = bot
        self.start_time = start_time or time.time()

    def register_routes(self, app: web.Application) -> None:
        app.router.add_get("/admin", self.handle_index)
        app.router.add_get("/api/admin/overview", self.handle_overview)
        app.router.add_get("/api/admin/users", self.handle_users)
        app.router.add_post("/api/admin/users/{user_id}/ban", self.handle_ban_user)
        app.router.add_post("/api/admin/users/{user_id}/vip", self.handle_vip_user)
        app.router.add_post("/api/admin/users/{user_id}/points", self.handle_points_user)
        app.router.add_get("/api/admin/texts", self.handle_get_texts)
        app.router.add_put("/api/admin/texts", self.handle_put_text)
        app.router.add_delete("/api/admin/texts", self.handle_delete_text)
        app.router.add_get("/api/admin/settings", self.handle_get_settings)
        app.router.add_put("/api/admin/settings", self.handle_put_settings)
        app.router.add_post("/api/admin/broadcast", self.handle_broadcast)

    def _authenticate(self, request: web.Request) -> Optional[int]:
        """Validate Telegram WebApp initData header and verify admin ID."""
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        user = verify_telegram_init_data(init_data, config.bot.token)
        if not user:
            return None
        uid = int(user.get("id", 0))
        if uid not in config.bot.admins:
            return None
        return uid

    def _unauthorized(self) -> web.Response:
        return web.json_response({"ok": False, "error": "Unauthorized: valid admin Telegram initData required"}, status=401)

    async def handle_index(self, request: web.Request) -> web.Response:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return web.Response(text="Admin Mini App UI not found.", status=404)
        return web.FileResponse(index_file)

    async def handle_overview(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        stats = await self.db.get_stats()
        settings = await self.db.get_all_settings()
        return web.json_response({
            "ok": True,
            "uptime_seconds": round(time.time() - self.start_time, 1),
            "stats": stats,
            "maintenance_mode": settings.get("maintenance_mode", "false") == "true",
            "total_texts": sum(len(v) for v in i18n.get_all_cached().values()),
        })

    async def handle_users(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        q = request.query.get("q", "")
        limit = min(100, int(request.query.get("limit", "50") or "50"))
        offset = max(0, int(request.query.get("offset", "0") or "0"))
        users = await self.db.search_users(query=q, limit=limit, offset=offset)
        return web.json_response({"ok": True, "users": users})

    async def handle_ban_user(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        uid = int(request.match_info["user_id"])
        body = await request.json()
        is_banned = bool(body.get("is_banned", True))
        reason = body.get("reason")
        await self.db.set_ban(uid, is_banned=is_banned, reason=reason)
        return web.json_response({"ok": True, "user_id": uid, "is_banned": is_banned})

    async def handle_vip_user(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        uid = int(request.match_info["user_id"])
        body = await request.json()
        grant = bool(body.get("grant", True))
        if grant:
            days = int(body.get("days", 30) or 30)
            plan = str(body.get("plan", "pro"))
            sub = await self.db.create_subscription(uid, plan=plan, duration_days=days)
            return web.json_response({"ok": True, "user_id": uid, "vip": True, "subscription": sub})
        await self.db.revoke_subscription(uid)
        return web.json_response({"ok": True, "user_id": uid, "vip": False})

    async def handle_points_user(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        uid = int(request.match_info["user_id"])
        body = await request.json()
        delta = int(body.get("delta", 0))
        new_balance = await self.db.adjust_user_points(uid, delta)
        return web.json_response({"ok": True, "user_id": uid, "points": new_balance})

    async def handle_get_texts(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        lang = request.query.get("lang")
        rows = await self.db.get_all_texts(lang=lang)
        return web.json_response({"ok": True, "texts": rows, "languages": list(i18n.SUPPORTED_LANGUAGES.keys())})

    async def handle_put_text(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        body = await request.json()
        key = str(body.get("key", "")).strip()
        lang = str(body.get("lang", "en")).strip().lower()
        value = str(body.get("value", ""))
        if not key:
            return web.json_response({"ok": False, "error": "key is required"}, status=400)
        await i18n.set_text(self.db, key=key, lang=lang, value=value)
        return web.json_response({"ok": True, "key": key, "lang": lang})

    async def handle_delete_text(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        body = await request.json()
        key = str(body.get("key", "")).strip()
        lang = str(body.get("lang", "en")).strip().lower()
        ok = await i18n.delete_text(self.db, key=key, lang=lang)
        return web.json_response({"ok": ok})

    async def handle_get_settings(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        saved = await self.db.get_all_settings()
        merged = {**DEFAULT_SAAS_SETTINGS, **saved}
        return web.json_response({"ok": True, "settings": merged})

    async def handle_put_settings(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        body = await request.json()
        updates = body.get("settings", {})
        if not isinstance(updates, dict):
            return web.json_response({"ok": False, "error": "settings object required"}, status=400)
        for k, v in updates.items():
            await self.db.set_setting(str(k), str(v))
        return web.json_response({"ok": True, "updated": len(updates)})

    async def handle_broadcast(self, request: web.Request) -> web.Response:
        if not self._authenticate(request):
            return self._unauthorized()
        if not self.bot:
            return web.json_response({"ok": False, "error": "Bot instance not attached"}, status=503)
        body = await request.json()
        text = str(body.get("text", "")).strip()
        target = str(body.get("target", "active"))
        if not text:
            return web.json_response({"ok": False, "error": "Message text is required"}, status=400)

        user_ids = await self.db.get_all_active_user_ids()
        if target == "vip":
            vip_ids = []
            for uid in user_ids:
                if await self.db.is_subscription_active(uid):
                    vip_ids.append(uid)
            user_ids = vip_ids

        sent, failed = 0, 0
        for uid in user_ids:
            try:
                await self.bot.send_message(chat_id=uid, text=text, parse_mode="HTML")
                sent += 1
            except Exception:
                failed += 1
        return web.json_response({"ok": True, "total": len(user_ids), "sent": sent, "failed": failed})
