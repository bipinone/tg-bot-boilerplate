"""Minimal Admin Launcher — chat-based admin menus are replaced by the SaaS WebApp Mini App."""

import os
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

from app.bot.filters.admin import IsAdminFilter
from app.config import config

router = Router(name="admin_webapp_launcher")
router.message.filter(IsAdminFilter())


def _resolve_admin_webapp_url() -> str:
    """Resolve public HTTPS URL for the Admin Mini App."""
    base = (
        os.getenv("WEBAPP_URL", "").strip()
        or os.getenv("MINIAPP_URL", "").strip()
        or config.webhook.url.strip()
    )
    if base:
        base = base.rstrip("/")
        return base if base.endswith("/admin") else f"{base}/admin"
    return f"http://localhost:{config.health.port}/admin"


@router.message(Command("admin", "panel"))
async def open_admin_webapp(message: Message):
    """Launches the SaaS Admin WebApp Mini App (zero chat-menu clutter)."""
    url = _resolve_admin_webapp_url()

    if url.startswith("https://"):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Open SaaS Admin Panel 🚀", web_app=WebAppInfo(url=url))]
        ])
        note = "Tap below to open the full SaaS Admin Mini App:"
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Open Local Admin Panel 🌐", url=url)]
        ])
        note = (
            "Local Admin Panel is running.\n"
            "<i>Set <code>WEBAPP_URL=https://your-domain</code> in .env (or reverse proxy) for embedded Telegram Mini App mode.</i>"
        )

    await message.reply(
        f"🎛️ <b>TeleCore SaaS Admin Control</b>\n\n{note}",
        reply_markup=kb,
        parse_mode="HTML",
    )
