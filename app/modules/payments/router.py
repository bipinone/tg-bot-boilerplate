from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, LabeledPrice, PreCheckoutQuery

from app.database.session import DatabaseSession

router = Router(name="payments_module")


@router.message(Command("donate", "pay", "buy"))
async def create_invoice(message: Message, db: DatabaseSession):
    """Sends a Telegram Stars invoice using live DB SaaS pricing."""
    enabled = await db.get_setting("payments_enabled", "true")
    if enabled and enabled.lower() not in ("true", "1", "yes", "on"):
        await message.reply("⚠️ Payments are currently disabled by the administrator.")
        return

    try:
        price = max(1, int(await db.get_setting("stars_vip_price", "100") or "100"))
    except ValueError:
        price = 100

    prices = [LabeledPrice(label="VIP Supporter", amount=price)]

    await message.answer_invoice(
        title="TeleCore Premium VIP",
        description="Unlock exclusive Pro/VIP features.",
        payload="vip_pro_tier",
        currency="XTR",
        prices=prices,
    )


@router.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery):
    """Answers pre-checkout queries to confirm purchase."""
    await pre_checkout_query.answer(ok=True)


@router.message(lambda msg: msg.successful_payment is not None)
async def successful_payment_handler(message: Message, db: DatabaseSession):
    """Grants VIP subscription automatically upon successful Telegram Stars payment."""
    total = message.successful_payment.total_amount
    currency = message.successful_payment.currency
    try:
        days = max(1, int(await db.get_setting("vip_duration_days", "30") or "30"))
    except ValueError:
        days = 30

    await db.create_subscription(message.from_user.id, plan="pro", duration_days=days)
    await message.reply(
        f"🎉 <b>Thank you!</b> Your payment of <code>{total} {currency}</code> was successful!\n"
        f"⭐ <b>VIP Pro</b> is now active for <code>{days} days</code>.",
        parse_mode="HTML",
    )
