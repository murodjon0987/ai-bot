import asyncio
import logging
import os
import time
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BotCommand,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

import config
import database as db
from legacy_handlers import register_legacy_handlers

if not config.BOT_TOKEN:
    raise ValueError("BOT_TOKEN (yoki TEST_BOT_TOKEN) topilmadi! .env faylini tekshiring.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

bot = Bot(token=config.BOT_TOKEN)
dp = Dispatcher()

TEMP_DIR = os.path.join(os.path.dirname(__file__), "temp_photos")
os.makedirs(TEMP_DIR, exist_ok=True)
PORT = int(os.getenv("PORT", 8080))

user_pending_photos = {}


def get_main_keyboard() -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="💌 To'y taklifnomasi")],
        [KeyboardButton(text="🪪 3x4 hujjat foto")],
        [KeyboardButton(text="🎁 Limit olish")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def format_start_greeting(full_name: str | None, first_name: str | None) -> str:
    candidate = (full_name or first_name or "").strip()
    # Agar ism bo'sh yoki faqat emoji/belgilardan iborat bo'lsa (harf/raqam yo'q)
    if not candidate or not any(ch.isalnum() for ch in candidate):
        return "Salom! 👋"
    return f"Salom, {candidate}! 👋"


def is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


@dp.message(Command("cancel"))
async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Bekor qilindi. Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
        reply_markup=get_main_keyboard(),
    )


@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    username = message.from_user.username
    full_name = message.from_user.full_name

    # Eski DB jadvali bilan moslik uchun foydalanuvchi yaratish (telefon so'ralmaydi)
    await db.get_or_create_user(user_id, username, full_name, referrer_id=None)
    await db.get_or_create_ref_code(user_id)
    limits = await db.get_daily_limits(user_id)

    greeting = format_start_greeting(full_name, message.from_user.first_name)
    text = (
        f"{greeting}\n"
        "Tekin Foto Studiyaga xush kelibsiz. Men ikki ishni tekin va tez bajaraman:\n\n"
        "💌 To'y taklifnomasi — ism, sana, manzil yozasiz, taklifnoma tayyor\n"
        "🪪 3x4 hujjat foto — rasm yuborasiz, oq fonli chop varag'i tayyor\n\n"
        f"Bugungi tekin limitingiz: taklifnoma {limits['invite_left']} ta, 3x4 {limits['photo_3x4_left']} ta.\n"
        "👇 Tanlang:"
    )
    await message.answer(text, reply_markup=get_main_keyboard())


@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    await message.answer(
        "Taklifnoma yaratish uchun 💌 tugmasini, 3x4 foto uchun 🪪 tugmasini bosing. "
        "Bekor qilish: /cancel. Limit: /limit. Maxfiylik: /privacy.",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("privacy"))
async def cmd_privacy(message: types.Message):
    await message.answer(
        "Rasmlaringiz faqat natijani tayyorlash uchun ishlatiladi va 1 soatdan keyin avtomatik o'chiriladi. "
        "Telefon raqamingiz so'ralmaydi. Rasmlar AI'ga yuborilmaydi (3x4 qurilmamizda qayta ishlanadi).",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("limit"))
async def cmd_limit(message: types.Message):
    limits = await db.get_daily_limits(message.from_user.id)
    a = limits["invite_left"]
    b = limits["photo_3x4_left"]
    if a == 0 and b == 0:
        text = (
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 🎁 Limit olish tugmasini bosing."
        )
    else:
        text = (
            f"Bugungi qolgan limit: taklifnoma {a}, 3x4 {b}. "
            "Yangilanish: ertaga 00:00 (Toshkent). 🎁 Limit olish uchun do'stlaringizni taklif qiling."
        )
    await message.answer(text, reply_markup=get_main_keyboard())


@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    stats = await db.get_v2_stats()
    text = (
        f"📊 Statistika ({stats['date_uz']}, Toshkent):\n\n"
        f"👥 Jami foydalanuvchilar: {stats['total_users']}\n"
        f"💌 Bugungi taklifnomalar: {stats['invite_today']}\n"
        f"🪪 Bugungi 3x4 rasmlar: {stats['photo_3x4_today']}\n"
        f"🎁 Tasdiqlangan referral bonuslar: {stats['total_ref_rewards']}"
    )
    await message.answer(text)


@dp.message(F.text == "💌 To'y taklifnomasi")
async def btn_wedding_invite(message: types.Message):
    limits = await db.get_daily_limits(message.from_user.id)
    if limits["invite_left"] <= 0:
        await message.answer(
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 🎁 Limit olish tugmasini bosing.",
            reply_markup=get_main_keyboard(),
        )
        return
    await message.answer(
        "💌 To'y taklifnomasi bo'limi tayyorlanmoqda (keyingi bosqichda ishga tushadi).",
        reply_markup=get_main_keyboard(),
    )


@dp.message(F.text == "🪪 3x4 hujjat foto")
async def btn_passport_3x4(message: types.Message):
    limits = await db.get_daily_limits(message.from_user.id)
    if limits["photo_3x4_left"] <= 0:
        await message.answer(
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 🎁 Limit olish tugmasini bosing.",
            reply_markup=get_main_keyboard(),
        )
        return
    await message.answer(
        "🪪 3x4 hujjat foto bo'limi tayyorlanmoqda (keyingi bosqichda ishga tushadi).",
        reply_markup=get_main_keyboard(),
    )


@dp.message(F.text == "🎁 Limit olish")
async def btn_get_limit(message: types.Message):
    ref_code = await db.get_or_create_ref_code(message.from_user.id)
    ref_link = f"https://t.me/{config.BOT_USERNAME}?start=ref_{ref_code}"
    await message.answer(
        f"🎁 Do'stingiz botga kirib birinchi natijasini olsa, sizga +1 limit beriladi. "
        f"Sizning havolangiz: {ref_link}",
        reply_markup=get_main_keyboard(),
        disable_web_page_preview=True,
    )


# Eski bo'limlar faqat feature flag yoqilganda ulanadi
if config.FEATURE_PAYMENTS or config.FEATURE_LEGACY_AI:
    register_legacy_handlers(dp, bot, TEMP_DIR, user_pending_photos)


# Xizmat bo'lmagan har qanday xabar (matn/stiker/rasm va h.k.)
@dp.message()
async def fallback_message(message: types.Message):
    await message.answer(
        "Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
        reply_markup=get_main_keyboard(),
    )


async def cleanup_expired_temp_files():
    """temp_photos ichidagi 1 soatdan oshgan fayllarni avtomatik o'chirish."""
    while True:
        try:
            now = time.time()
            for fname in os.listdir(TEMP_DIR):
                fpath = os.path.join(TEMP_DIR, fname)
                if os.path.isfile(fpath):
                    if now - os.path.getmtime(fpath) > config.FILE_TTL_SECONDS:
                        os.remove(fpath)
        except Exception as e:
            logger.warning(f"Temp fayllarni tozalashda ogohlantirish: {e}")
        await asyncio.sleep(600)


async def sync_bot_metadata():
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Botni boshlash"),
            BotCommand(command="help", description="Yordam"),
            BotCommand(command="limit", description="Bugungi tekin limit"),
            BotCommand(command="privacy", description="Maxfiylik siyosati"),
            BotCommand(command="cancel", description="Amalni bekor qilish"),
        ])
        await bot.set_my_name("Tekin Foto Studiya")
        await bot.set_my_short_description(
            "To'y taklifnomasi va 3x4 hujjat foto — tekin, tez, qulay. Ism va sanani yozing, tayyor! 💌"
        )
        await bot.set_my_description(
            "Tekin Foto Studiya — to'y va hujjat uchun tez yordamchi.\n\n"
            "💌 To'y taklifnomasi: ism, sana va manzilni yozing — chiroyli taklifnoma tayyor "
            "(Telegram, Instagram va chop uchun)\n"
            "🪪 3x4 hujjat foto: rasm yuboring — oq fonli, 6 talik chop varag'i tayyor\n\n"
            "Ro'yxatdan o'tish shart emas. Har kuni tekin limit bor. Boshlash uchun /start bosing."
        )
    except Exception as e:
        logger.warning(f"Bot metadata sinxronlashda ogohlantirish: {e}")


async def handle_ping(request):
    return web.Response(text="Bot is alive and running!")


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_ping)
    app.router.add_get("/ping", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"Keep-alive web server {PORT}-portda ishga tushdi.")


async def main():
    await db.init_db()
    await sync_bot_metadata()
    asyncio.create_task(cleanup_expired_temp_files())
    await start_web_server()
    mode = "TEST" if config.USE_TEST_BOT else "PROD"
    logger.info(f"[{mode}] Bot @{config.BOT_USERNAME} polling rejimida ishga tushdi!")
    await dp.start_polling(bot, skip_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
