import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from app.config import config
from app.database.session import DatabaseSession
from app.modules.admin.webapp import AdminWebApp, verify_telegram_init_data
from app.modules.ai.service import ai_service
from app.modules.i18n.service import I18nService


def build_init_data(user_id: int, bot_token: str, auth_date: int | None = None) -> str:
    ts = str(auth_date or int(time.time()))
    user_json = json.dumps({"id": user_id, "first_name": "Bipin", "username": "bipinone"}, separators=(",", ":"))
    pairs = {"auth_date": ts, "query_id": "AAEAAAE", "user": user_json}
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    pairs["hash"] = sig
    return urlencode(pairs)


class TestSaaSAdminMiniApp(AioHTTPTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "test_saas.sqlite3")
        self.db = DatabaseSession(self.db_path)
        await self.db.init_models()

        self._orig_token = config.bot.token
        self._orig_admins = list(config.bot.admins)
        config.bot.token = "999999:TEST_BOT_TOKEN"
        config.bot.admins = [111222333]
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        config.bot.token = self._orig_token
        config.bot.admins = self._orig_admins
        await self.db.close()
        self._tmp.cleanup()

    async def get_application(self) -> web.Application:
        app = web.Application()
        AdminWebApp(db=self.db).register_routes(app)
        return app

    async def test_init_data_hmac_verification(self):
        valid = build_init_data(111222333, config.bot.token)
        user = verify_telegram_init_data(valid, config.bot.token)
        self.assertIsNotNone(user)
        self.assertEqual(user["id"], 111222333)

        # Tampered signature must fail
        self.assertIsNone(verify_telegram_init_data(valid + "tamper", config.bot.token))
        # Expired auth_date must fail
        expired = build_init_data(111222333, config.bot.token, auth_date=int(time.time()) - 200000)
        self.assertIsNone(verify_telegram_init_data(expired, config.bot.token))

    async def test_dynamic_db_texts_and_i18n_sync(self):
        svc = I18nService()
        await svc.sync_with_db(self.db)
        self.assertTrue(len(svc.get_all_cached().get("en", {})) > 0)

        await svc.set_text(self.db, "custom_greeting", "en", "Hello {name}!")
        self.assertEqual(svc.t("custom_greeting", "en", name="Bipin"), "Hello Bipin!")
        self.assertEqual(await self.db.get_text("custom_greeting", "en"), "Hello {name}!")

        deleted = await svc.delete_text(self.db, "custom_greeting", "en")
        self.assertTrue(deleted)
        self.assertIsNone(await self.db.get_text("custom_greeting", "en"))

    async def test_ai_config_reads_db_saas_settings(self):
        await self.db.set_setting("ai_provider", "gemini")
        await self.db.set_setting("ai_api_key", "db-secret-key")
        await self.db.set_setting("ai_model", "gemini-2.5-flash")
        cfg = await ai_service.resolve_config(self.db)
        self.assertEqual(cfg["provider"], "gemini")
        self.assertEqual(cfg["api_key"], "db-secret-key")
        self.assertEqual(cfg["model"], "gemini-2.5-flash")

    async def test_admin_webapp_api_endpoints(self):
        # Unauthenticated request must return 401
        r_unauth = await self.client.get("/api/admin/overview")
        self.assertEqual(r_unauth.status, 401)

        # Non-admin user must return 401
        non_admin_hdr = {"X-Telegram-Init-Data": build_init_data(999888777, config.bot.token)}
        r_nonadmin = await self.client.get("/api/admin/overview", headers=non_admin_hdr)
        self.assertEqual(r_nonadmin.status, 401)

        # Valid admin requests
        hdr = {"X-Telegram-Init-Data": build_init_data(111222333, config.bot.token)}
        await self.db.upsert_user(555, "testuser", "Test")

        r_ui = await self.client.get("/admin")
        self.assertEqual(r_ui.status, 200)

        r_ov = await self.client.get("/api/admin/overview", headers=hdr)
        self.assertEqual(r_ov.status, 200)
        ov = await r_ov.json()
        self.assertEqual(ov["stats"]["total_users"], 1)

        # Update text via API
        r_txt = await self.client.put(
            "/api/admin/texts",
            headers=hdr,
            json={"key": "welcome", "lang": "en", "value": "Updated Welcome!"},
        )
        self.assertEqual(r_txt.status, 200)
        self.assertEqual(await self.db.get_text("welcome", "en"), "Updated Welcome!")

        # Update SaaS settings via API
        r_set = await self.client.put(
            "/api/admin/settings",
            headers=hdr,
            json={"settings": {"maintenance_mode": "true", "stars_vip_price": "250"}},
        )
        self.assertEqual(r_set.status, 200)
        self.assertEqual(await self.db.get_setting("stars_vip_price"), "250")

        # Ban & VIP & Points via API
        r_vip = await self.client.post("/api/admin/users/555/vip", headers=hdr, json={"grant": True, "days": 30})
        self.assertEqual(r_vip.status, 200)
        self.assertTrue(await self.db.is_subscription_active(555))

        r_pts = await self.client.post("/api/admin/users/555/points", headers=hdr, json={"delta": 50})
        self.assertEqual(r_pts.status, 200)
        self.assertEqual((await r_pts.json())["points"], 50)

        r_ban = await self.client.post("/api/admin/users/555/ban", headers=hdr, json={"is_banned": True})
        self.assertEqual(r_ban.status, 200)
        self.assertTrue(await self.db.is_user_banned(555))

    async def test_rate_limit_middleware_reads_db_setting(self):
        from types import SimpleNamespace
        from app.bot.middlewares.rate_limit import RateLimitMiddleware

        mw = RateLimitMiddleware(limit_seconds=5.0)
        await self.db.set_setting("rate_limit_seconds", "0.0")
        calls = 0

        async def dummy_handler(event, data):
            nonlocal calls
            calls += 1
            return "ok"

        fake_event = SimpleNamespace(from_user=SimpleNamespace(id=777, is_bot=False))
        await mw(dummy_handler, fake_event, {"db": self.db})
        await mw(dummy_handler, fake_event, {"db": self.db})
        self.assertEqual(calls, 2)
