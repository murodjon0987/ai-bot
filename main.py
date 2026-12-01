import asyncio
import logging
import os
import time
import urllib.parse
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BotCommand,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaDocument,
    KeyboardButton,
    LabeledPrice,
    PreCheckoutQuery,
    ReplyKeyboardMarkup,
)

import config
import database as db
import photo_3x4
from security import RateLimitMiddleware, admin_only, heavy_rate_limiter
from states import UserStates
from legacy_handlers import register_legacy_handlers

if not config.BOT_TOKEN:
    raise ValueError("BOT_TOKEN (yoki TEST_BOT_TOKEN) topilmadi! .env faylini tekshiring.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(os.path.dirname(__file__), "bot.log"), encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

bot = Bot(token=config.BOT_TOKEN)
dp = Dispatcher()
dp.message.middleware(RateLimitMiddleware())
dp.callback_query.middleware(RateLimitMiddleware())

TEMP_DIR = os.path.join(os.path.dirname(__file__), "temp_photos")
os.makedirs(TEMP_DIR, exist_ok=True)
PORT = int(os.getenv("PORT", 8080))

user_pending_photos = {}
processing_3x4_users: set[int] = set()

MAX_FILE_BYTES = config.MAX_IMAGE_MB * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}


def get_main_keyboard() -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="🪪 3x4 hujjat foto"), KeyboardButton(text="🇺🇸 Hujjat Foto PRO")],
        [KeyboardButton(text="👔 Biznes Portret"), KeyboardButton(text="⭐ Balans to'ldirish")],
        [KeyboardButton(text="👤 Profilim / Balans"), KeyboardButton(text="👥 Do'stlarni taklif qilish")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


REQUIRED_CHANNEL = "@my_shaxsiyolam"
REQUIRED_CHANNEL_URL = "https://t.me/my_shaxsiyolam"


def get_sub_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Kanalga obuna bo'lish", url=REQUIRED_CHANNEL_URL)],
            [InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="check_sub")],
        ]
    )


async def is_user_subscribed(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(REQUIRED_CHANNEL, user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception as e:
        logger.warning(f"Kanal obunasini tekshirishda xatolik ({REQUIRED_CHANNEL}): {e}")
        return False


async def ensure_phone_verified(message: types.Message, state: FSMContext) -> bool:
    """Foydalanuvchi @my_shaxsiyolam kanaliga obuna bo'lganligini tekshiradi."""
    if await is_user_subscribed(message.from_user.id):
        return True
    greeting = format_start_greeting(message.from_user.full_name, message.from_user.first_name)
    await message.answer(
        f"{greeting}\n"
        "Botdan foydalanish uchun quyidagi kanalimizga obuna bo'ling va <b>«✅ Obunani tekshirish»</b> tugmasini bosing 👇",
        reply_markup=get_sub_keyboard(),
        parse_mode="HTML",
    )
    return False


def get_back_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="⬅️ Orqaga")]],
        resize_keyboard=True,
    )


def get_3x4_retry_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔁 Boshqa rasm", callback_data="retry_3x4")]]
    )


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

    user = await db.get_or_create_user(user_id, username, full_name, referrer_id=None)
    await db.get_or_create_ref_code(user_id)
    if command.args and command.args.startswith("ref_"):
        ref_code = command.args.replace("ref_", "", 1).strip()
        await db.register_referral_on_start(user_id, ref_code)

    if not await is_user_subscribed(user_id):
        greeting = format_start_greeting(full_name, message.from_user.first_name)
        await message.answer(
            f"{greeting}\n"
            "Tekin Foto Studiyaga xush kelibsiz! Botdan foydalanish uchun quyidagi kanalga obuna bo'ling 👇",
            reply_markup=get_sub_keyboard(),
        )
        return

    limits = await db.get_daily_limits(user_id)
    greeting = format_start_greeting(full_name, message.from_user.first_name)
    text = (
        f"{greeting}\n"
        "Tekin Foto Studiyaga xush kelibsiz!\n\n"
        "🪪 3x4 hujjat foto, 🇺🇸 Hujjat Foto PRO (Green Card / Visa) va 👔 Biznes Portret — barchasi bitta botda!\n\n"
        f"Bugungi tekin limitingiz: barcha xizmatlar uchun {limits['photo_3x4_left']} ta.\n"
        "👇 Tanlang:"
    )
    await message.answer(text, reply_markup=get_main_keyboard())


@dp.message(F.contact)
async def handle_contact_verify(message: types.Message, state: FSMContext):
    contact = message.contact
    user_id = message.from_user.id
    if contact.user_id and contact.user_id != user_id:
        await message.answer(
            "⚠️ Iltimos, faqat o'zingizning telefon raqamingizni tugma orqali yuboring!",
            reply_markup=get_contact_keyboard(),
        )
        return

    phone = contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone

    await db.update_user_phone(user_id, phone, message.from_user.username, message.from_user.full_name)
    inviter_id = await db.complete_referral_if_eligible(user_id)
    if inviter_id:
        try:
            await bot.send_message(
                inviter_id,
                "🎁 Siz taklif qilgan do'stingiz telefon raqamini tasdiqlab botga qo'shildi! Sizga +1 bepul limit berildi.",
            )
        except Exception:
            pass

    await state.clear()
    limits = await db.get_daily_limits(user_id)
    greeting = format_start_greeting(message.from_user.full_name, message.from_user.first_name)
    await message.answer(
        f"✅ Raqamingiz tasdiqlandi! {greeting}\n"
        "Tekin Foto Studiyaga xush kelibsiz!\n\n"
        f"Bugungi tekin limitingiz: barcha xizmatlar uchun {limits['photo_3x4_left']} ta.\n"
        "👇 Tanlang:",
        reply_markup=get_main_keyboard(),
    )


@dp.callback_query(F.data == "check_sub")
async def cb_check_sub(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    if not await is_user_subscribed(user_id):
        await callback.answer("❌ Hali obuna bo'lmadingiz! Avval kanalga kiring.", show_alert=True)
        return
    await state.clear()
    await callback.answer("✅ Obuna tasdiqlandi!")
    try:
        await callback.message.delete()
    except Exception:
        pass
    limits = await db.get_daily_limits(user_id)
    greeting = format_start_greeting(callback.from_user.full_name, callback.from_user.first_name)
    await callback.message.answer(
        f"{greeting}\n"
        "Tekin Foto Studiyaga xush kelibsiz!\n\n"
        f"Bugungi tekin limitingiz: barcha xizmatlar uchun {limits['photo_3x4_left']} ta.\n"
        "👇 Tanlang:",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    await message.answer(
        "3x4 hujjat foto tayyorlash uchun 🪪 tugmasini bosing. "
        "Bekor qilish: /cancel. Limit: /limit. Maxfiylik: /privacy.",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("privacy"))
async def cmd_privacy(message: types.Message):
    await message.answer(
        "Rasmlaringiz faqat natijani tayyorlash uchun ishlatiladi va 1 soatdan keyin avtomatik o'chiriladi. "
        "Telefon raqamingiz faqat ro'yxatdan o'tish va soxta akkauntlardan himoya uchun saqlanadi, uchinchi shaxslarga berilmaydi. "
        "Rasmlar tashqi AI'ga yuborilmaydi (3x4 qurilmamizda qayta ishlanadi).",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("limit"))
async def cmd_limit(message: types.Message, state: FSMContext):
    if not await ensure_phone_verified(message, state):
        return
    limits = await db.get_daily_limits(message.from_user.id)
    b = limits["photo_3x4_left"]
    if b == 0:
        text = (
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasidan foydalaning."
        )
    else:
        text = (
            f"Bugungi qolgan limit: barcha xizmatlar uchun {b} ta. "
            "Yangilanish: ertaga 00:00 (Toshkent). Ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasidan foydalaning."
        )
    await message.answer(text, reply_markup=get_main_keyboard())


@dp.message(Command("stats"))
@admin_only
async def cmd_stats(message: types.Message):
    stats = await db.get_v2_stats()
    warn = ""
    if stats["cap_reached"]:
        warn = "\n\n⚠️ OGOHLANTIRISH: Global kunlik xarajat chegarasi (CAP) to'ldi!"
    elif stats["global_cap"] > 0 and stats["global_used_today"] >= stats["global_cap"] * 0.8:
        warn = "\n\n⚠️ OGOHLANTIRISH: Global kunlik chegara 80% dan oshdi!"
    text = (
        f"📊 Statistika ({stats['date_uz']}, Toshkent):\n\n"
        f"👥 Jami foydalanuvchilar: {stats['total_users']}\n"
        f"🪪 Bugungi 3x4 rasmlar: {stats['photo_3x4_today']}\n"
        f"📈 Global kunlik limit: {stats['global_used_today']} / {stats['global_cap']}\n"
        f"🎁 Tasdiqlangan referral bonuslar: {stats['total_ref_rewards']}{warn}"
    )
    await message.answer(text)


def _admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Umumiy statistika", callback_data="adm:stats")],
            [InlineKeyboardButton(text="👥 Oxirgi foydalanuvchilar", callback_data="adm:users")],
            [InlineKeyboardButton(text="⭐ Stars to'lovlar", callback_data="adm:payments")],
        ]
    )


@dp.message(Command("admin"))
@admin_only
async def cmd_admin(message: types.Message):
    await message.answer(
        "🔐 <b>Shaxsiy Admin Panel</b>\nKerakli bo'limni tanlang:",
        reply_markup=_admin_panel_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "adm:stats")
@admin_only
async def cb_admin_stats(callback: types.CallbackQuery):
    stats = await db.get_v2_stats()
    pay = await db.get_recent_stars_payments(limit=1)
    text = (
        f"📊 <b>Statistika ({stats['date_uz']})</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{stats['total_users']}</b>\n"
        f"🪪 Bugungi 3x4 rasmlar: <b>{stats['photo_3x4_today']}</b>\n"
        f"⭐ Jami tushgan Stars: <b>{pay['total_stars']} ⭐</b> ({pay['total_count']} ta to'lov)\n"
        f"🎁 Referral bonuslar: <b>{stats['total_ref_rewards']}</b>"
    )
    await callback.message.edit_text(text, reply_markup=_admin_panel_kb(), parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "adm:users")
@admin_only
async def cb_admin_users(callback: types.CallbackQuery):
    users = await db.get_recent_users(limit=15)
    if not users:
        text = "👥 Hozircha foydalanuvchilar yo'q."
    else:
        lines = ["👥 <b>Oxirgi 15 ta ro'yxatdan o'tganlar:</b>\n"]
        for i, u in enumerate(users, 1):
            uname = f"@{u['username']}" if u["username"] else u["full_name"] or str(u["user_id"])
            lines.append(f"{i}. <code>{u['user_id']}</code> | {uname} | {u['phone_number']} | {u['created_at']}")
        text = "\n".join(lines)
    await callback.message.edit_text(text, reply_markup=_admin_panel_kb(), parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "adm:payments")
@admin_only
async def cb_admin_payments(callback: types.CallbackQuery):
    pay = await db.get_recent_stars_payments(limit=15)
    if not pay["items"]:
        text = "⭐ Hozircha Stars to'lovlari yo'q."
    else:
        lines = [f"⭐ <b>Jami: {pay['total_stars']} ⭐ ({pay['total_count']} ta to'lov)</b>\n"]
        for i, p in enumerate(pay["items"], 1):
            uname = f"@{p['username']}" if p["username"] else p["full_name"] or str(p["user_id"])
            lines.append(f"{i}. {uname} (<code>{p['user_id']}</code>) — <b>{p['stars_amount']} ⭐</b> (+{p['credits_added']} rasm) | {p['created_at']}")
        text = "\n".join(lines)
    await callback.message.edit_text(text, reply_markup=_admin_panel_kb(), parse_mode="HTML")
    await callback.answer()


async def _prompt_3x4_photo(target_message: types.Message, state: FSMContext, user_id: int):
    if await db.is_global_cap_reached():
        await state.clear()
        await target_message.answer(
            "Bugungi limit tugadi, ertaga qayting.",
            reply_markup=get_main_keyboard(),
        )
        return
    limits = await db.get_daily_limits(user_id)
    if limits["photo_3x4_left"] <= 0:
        await state.clear()
        await target_message.answer(
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasidan foydalaning.",
            reply_markup=get_main_keyboard(),
        )
        return

    await state.update_data(mode_3x4="simple", suit_id="")
    await _ask_3x4_bg(target_message, state)


async def _ask_3x4_bg(message: types.Message, state: FSMContext):
    await state.set_state(UserStates.choosing_3x4_bg)
    bg_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⬜️ Oq"), KeyboardButton(text="🟦 Ko'k"), KeyboardButton(text="🟨 Sariq")],
            [KeyboardButton(text="⬅️ Orqaga")],
        ],
        resize_keyboard=True,
    )
    await message.answer("Orqa fon rangini tanlang:", reply_markup=bg_kb)


@dp.message(UserStates.choosing_3x4_bg, F.text)
async def handle_3x4_bg_pick(message: types.Message, state: FSMContext):
    if message.text == "⬅️ Orqaga":
        await state.clear()
        await message.answer("Boshlash uchun pastdagi tugmalardan birini tanlang 👇", reply_markup=get_main_keyboard())
        return
    bg_map = {
        "⬜️ Oq": "white", "Oq": "white",
        "🟦 Ko'k": "blue", "Ko'k": "blue",
        "🟨 Sariq": "yellow", "Sariq": "yellow",
    }
    bg_key = bg_map.get(message.text.strip())
    if not bg_key:
        await message.answer("Iltimos, orqa fon rangini tugmalardan tanlang: ⬜️ Oq, 🟦 Ko'k yoki 🟨 Sariq.")
        return
    await state.update_data(bg_key=bg_key)
    await state.set_state(UserStates.waiting_for_3x4_photo)
    await message.answer(
        "Yuzingiz aniq ko'rinadigan, to'g'ri qaragan, yorug' joyda olingan rasm yuboring. "
        "Quloqchin, ko'zoynak va bosh kiyimsiz bo'lsa yaxshi. Fayl sifatida yuborsangiz sifat yuqori bo'ladi.",
        reply_markup=get_back_keyboard(),
    )


@dp.message(F.text == "🪪 3x4 hujjat foto")
async def btn_passport_3x4(message: types.Message, state: FSMContext):
    if not await ensure_phone_verified(message, state):
        return
    await _prompt_3x4_photo(message, state, message.from_user.id)


@dp.callback_query(F.data == "retry_3x4")
async def cb_retry_3x4(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await _prompt_3x4_photo(callback.message, state, callback.from_user.id)


@dp.message(UserStates.waiting_for_3x4_photo, F.text == "⬅️ Orqaga")
async def handle_3x4_back(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
        reply_markup=get_main_keyboard(),
    )


@dp.message(UserStates.waiting_for_3x4_photo, F.photo | F.document)
async def handle_3x4_photo(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    if not heavy_rate_limiter.allow(user_id):
        await message.answer(
            "⏳ Juda tez rasm yuboryapsiz. Iltimos, 1 daqiqadan so'ng qayta urinib ko'ring.",
            reply_markup=get_back_keyboard(),
        )
        return
    if user_id in processing_3x4_users:
        await message.answer("⏳ Oldingi rasmingiz hali ishlanmoqda, iltimos kuting...")
        return

    limits = await db.get_daily_limits(user_id)
    if limits["photo_3x4_left"] <= 0:
        await state.clear()
        await message.answer(
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasini bosing.",
            reply_markup=get_main_keyboard(),
        )
        return

    file_id = None
    file_size = 0
    file_ext = ".jpg"

    if message.photo:
        photo_obj = message.photo[-1]
        file_id = photo_obj.file_id
        file_size = photo_obj.file_size or 0
    elif message.document:
        doc = message.document
        file_id = doc.file_id
        file_size = doc.file_size or 0
        orig_name = doc.file_name or ""
        ext_guess = os.path.splitext(orig_name)[1].lower()
        mime = (doc.mime_type or "").lower()
        if ext_guess and ext_guess not in ALLOWED_IMAGE_EXTS:
            await message.answer(
                "❌ Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring.",
                reply_markup=get_back_keyboard(),
            )
            return
        if mime and not (mime.startswith("image/") or ext_guess in ALLOWED_IMAGE_EXTS):
            await message.answer(
                "❌ Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring.",
                reply_markup=get_back_keyboard(),
            )
            return
        if ext_guess in ALLOWED_IMAGE_EXTS:
            file_ext = ext_guess

    if file_size > MAX_FILE_BYTES:
        await message.answer(
            f"❌ Fayl hajmi {config.MAX_IMAGE_MB} MB dan oshmasligi kerak. Kichikroq rasm yuboring.",
            reply_markup=get_back_keyboard(),
        )
        return

    processing_3x4_users.add(user_id)
    status_msg = await message.answer("⏳ Tekshirilmoqda va 3x4 tayyorlanmoqda...")

    ts = int(time.time() * 1000)
    input_path = os.path.join(TEMP_DIR, f"in_3x4_{user_id}_{ts}{file_ext}")
    single_png = os.path.join(TEMP_DIR, f"3x4_{user_id}_{ts}.png")
    sheet_png = os.path.join(TEMP_DIR, f"3x4_sheet_{user_id}_{ts}.png")
    sheet_pdf = os.path.join(TEMP_DIR, f"3x4_sheet_{user_id}_{ts}.pdf")

    try:
        tg_file = await bot.get_file(file_id)
        if (tg_file.file_size or 0) > MAX_FILE_BYTES:
            await status_msg.edit_text(
                f"❌ Fayl hajmi {config.MAX_IMAGE_MB} MB dan oshmasligi kerak."
            )
            return

        data_3x4 = await state.get_data()
        bg_key = data_3x4.get("bg_key", "white")
        mode_3x4 = data_3x4.get("mode_3x4", "simple")
        suit_id = data_3x4.get("suit_id", "")

        await bot.download_file(tg_file.file_path, input_path)
        if mode_3x4 == "suit" and suit_id:
            await asyncio.wait_for(
                photo_3x4.process_suit_3x4_photo(input_path, single_png, sheet_png, sheet_pdf, suit_id=suit_id, bg_key=bg_key),
                timeout=300.0,
            )
            final_caption = "Kostyum raqamli qo'yilgan. Rasmiy hujjatlar uchun Oddiy 3x4 dan foydalaning."
        else:
            await asyncio.wait_for(
                photo_3x4.process_3x4_photo(input_path, single_png, sheet_png, sheet_pdf, bg_key=bg_key),
                timeout=300.0,
            )
            final_caption = (
                "Chop etishga tayyor. Foto-ustaxonada 10x15 sm qog'ozga 100% o'lchamda chop eting. "
                "Rasmiy hujjat talablari idora bo'yicha farq qiladi, topshiriladigan joyni tekshiring."
            )

        # Natijani bitta xabarda (media_group) yuborish
        await message.answer_media_group(
            media=[
                InputMediaDocument(media=FSInputFile(single_png, filename="3x4_rasm.png")),
                InputMediaDocument(media=FSInputFile(sheet_png, filename="3x4_9talik_varaq.png")),
                InputMediaDocument(
                    media=FSInputFile(sheet_pdf, filename="3x4_10x15_chop.pdf"),
                    caption=f"🪪 3x4 hujjat foto (354×472 px, 300 dpi) + 9 talik 10×15 sm varaq\n\n{final_caption}",
                ),
            ]
        )

        # Faqat muvaffaqiyatli yuborilgandan keyin limit yechiladi
        await db.consume_3x4_limit(user_id)
        inviter_id = await db.complete_referral_if_eligible(user_id)
        if inviter_id:
            try:
                await bot.send_message(
                    inviter_id,
                    "🎁 Siz taklif qilgan do'stingiz birinchi natijasini oldi! Sizga +1 bepul limit berildi.",
                )
            except Exception:
                pass
        await state.clear()
        try:
            await status_msg.delete()
        except Exception:
            pass
        await message.answer(
            "Tayyor! Yana rasm kerak bo'lsa pastdagi tugmadan foydalaning 👇",
            reply_markup=get_main_keyboard(),
        )

    except photo_3x4.SuitRejectedError as se:
        switch_kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🪪 Oddiy 3x4 qilish", callback_data="switch_simple_3x4")]]
        )
        try:
            await status_msg.edit_text(f"⚠️ {se}", reply_markup=switch_kb)
        except Exception:
            await message.answer(f"⚠️ {se}", reply_markup=switch_kb)
    except photo_3x4.PhotoValidationError as ve:
        try:
            await status_msg.edit_text(f"⚠️ {ve}\n\nIltimos, boshqa rasm yuboring yoki ⬅️ Orqaga tugmasini bosing.")
        except Exception:
            await message.answer(f"⚠️ {ve}\n\nIltimos, boshqa rasm yuboring yoki ⬅️ Orqaga tugmasini bosing.", reply_markup=get_back_keyboard())
    except asyncio.TimeoutError:
        logger.warning(f"3x4 timeout user_id={user_id}")
        try:
            await status_msg.edit_text(
                "⏳ Serverda yuklama yuqori bo'lgani sababli vaqt tugadi. Limitingiz yechilmadi, iltimos qayta yuborib ko'ring."
            )
        except Exception:
            await message.answer(
                "⏳ Serverda yuklama yuqori bo'lgani sababli vaqt tugadi. Limitingiz yechilmadi, iltimos qayta yuborib ko'ring."
            )
    except Exception as e:
        logger.exception(f"3x4 processing error user_id={user_id}: {e}")
        try:
            await status_msg.edit_text(
                "Kechirasiz, texnik xatolik yuz berdi. Limitingiz yechilmadi, iltimos birozdan so'ng qayta urinib ko'ring."
            )
        except Exception:
            await message.answer(
                "Kechirasiz, texnik xatolik yuz berdi. Limitingiz yechilmadi, iltimos birozdan so'ng qayta urinib ko'ring."
            )
    finally:
        processing_3x4_users.discard(user_id)
        for p in (input_path, single_png, sheet_png, sheet_pdf):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


@dp.message(UserStates.waiting_for_3x4_photo)
async def handle_3x4_invalid_input(message: types.Message):
    await message.answer(
        "Iltimos, rasm yuboring (JPEG, PNG, WebP yoki HEIC) yoki ⬅️ Orqaga tugmasini bosing.",
        reply_markup=get_back_keyboard(),
    )


def build_referral_content(prof: dict) -> tuple[str, InlineKeyboardMarkup]:
    bot_user = (config.BOT_USERNAME or "fotostudyo_bot").lstrip("@")
    ref_link = f"https://t.me/{bot_user}?start=ref_{prof['ref_code']}"
    share_text = (
        "📸 Tekin Foto Studiya botida 3x4 hujjat rasmlarni tez va bepul tayyorlang!\n\n"
        f"👉 Boshlash uchun havola: {ref_link}"
    )
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote(share_text)}"

    text = (
        "👥 <b>Do'stlaringizni taklif qiling va bepul urinishlar oling!</b>\n\n"
        "Har bir taklif qilgan do'stingiz botga kirib raqamini tasdiqlaganda, "
        "sizga <b>+2 ta bepul urinish</b> beriladi!\n\n"
        "🔗 <b>Sizning shaxsiy taklif havolangiz:</b>\n"
        f"<code>{ref_link}</code>\n\n"
        f"📊 <b>Hozirgacha taklif qilingan:</b> <b>{prof['referred_friends']} kishi</b>\n\n"
        "👇 <i>Havolani do'stlaringiz va guruhlarga yuboring:</i>"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📲 Do'stlarga ulashish", url=share_url)],
        ]
    )
    return text, ikb


def build_profile_content(prof: dict) -> tuple[str, InlineKeyboardMarkup]:
    raw_phone = (prof.get("phone_number") or "").strip()
    if raw_phone and raw_phone != "Biriktirilmagan":
        phone = raw_phone if raw_phone.startswith("+") else f"+{raw_phone}"
    else:
        phone = "Biriktirilmagan"

    text = (
        "👤 <b>Sizning profilingiz:</b>\n\n"
        f"🆔 <b>ID:</b> <code>{prof['user_id']}</code>\n"
        f"📱 <b>Telefon:</b> <code>{phone}</code>\n"
        f"⚡ <b>Mavjud balansingiz:</b> <b>{prof['photo_3x4_left']} ta 3x4 rasm</b>\n"
        f"🖼 <b>Ishlov berilgan jami rasmlar:</b> <b>{prof['total_processed']} ta</b>\n"
        f"👥 <b>Taklif qilgan do'stlaringiz:</b> <b>{prof['referred_friends']} ta</b>\n\n"
        "💳 <i>Balansni to'ldirish uchun <b>«👥 Do'stlarni taklif qilish»</b> tugmasidan foydalaning.</i>"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⭐ Balans to'ldirish (Stars)", callback_data="open_stars_shop")],
            [InlineKeyboardButton(text="👥 Do'stlarni taklif qilish", callback_data="show_referral_info")],
        ]
    )
    return text, ikb


@dp.message(F.text.in_({"👤 Profilim / Balans", "👤 Profilim", "/profile", "/profil", "/balans", "/balance"}))
async def btn_profile_balance(message: types.Message, state: FSMContext):
    await state.clear()
    if not await ensure_phone_verified(message, state):
        return
    prof = await db.get_user_profile(message.from_user.id)
    text, ikb = build_profile_content(prof)
    await message.answer(text, reply_markup=ikb, parse_mode="HTML")


@dp.message(F.text.in_({"👥 Do'stlarni taklif qilish", "🎁 Limit olish", "/referral", "/taklif", "/invite", "/share"}))
async def btn_referral_info(message: types.Message, state: FSMContext):
    await state.clear()
    if not await ensure_phone_verified(message, state):
        return
    prof = await db.get_user_profile(message.from_user.id)
    text, ikb = build_referral_content(prof)
    await message.answer(text, reply_markup=ikb, parse_mode="HTML", disable_web_page_preview=True)


@dp.callback_query(F.data == "show_referral_info")
async def cb_show_referral_info(callback: types.CallbackQuery, state: FSMContext):
    prof = await db.get_user_profile(callback.from_user.id)
    text, ikb = build_referral_content(prof)
    await callback.message.answer(text, reply_markup=ikb, parse_mode="HTML", disable_web_page_preview=True)
    await callback.answer()


STARS_PACKAGES = {
    "pack_10": {"credits": 10, "stars": 15, "uzs": "~3 800 so'm", "title": "10 ta 3x4 rasm"},
    "pack_30": {"credits": 30, "stars": 35, "uzs": "~8 900 so'm", "title": "30 ta 3x4 rasm"},
    "pack_100": {"credits": 100, "stars": 100, "uzs": "25 400 so'm", "title": "100 ta 3x4 rasm"},
}


def build_stars_shop_content() -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "⭐ <b>Telegram Stars orqali balans to'ldirish</b>\n\n"
        "Quyidagi paketlardan birini tanlang:\n"
        "• <b>10 ta 3x4 rasm</b> — <b>15 ⭐</b> (~3 800 so'm)\n"
        "• <b>30 ta 3x4 rasm</b> — <b>35 ⭐</b> (~8 900 so'm)\n"
        "• <b>100 ta 3x4 rasm</b> — <b>100 ⭐</b> (25 400 so'm)\n\n"
        "💡 <i>1 ⭐ ≈ 254 so'm (Telegram rasmiy narxi: 100 ⭐ = 25 399 so'm). To'lov Telegram ichida xavfsiz va avtomatik amalga oshiriladi.</i>"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="10 ta rasm — 15 ⭐ (~3 800 so'm)", callback_data="buy_stars:pack_10")],
            [InlineKeyboardButton(text="30 ta rasm — 35 ⭐ (~8 900 so'm)", callback_data="buy_stars:pack_30")],
            [InlineKeyboardButton(text="100 ta rasm — 100 ⭐ (25 400 so'm)", callback_data="buy_stars:pack_100")],
            [InlineKeyboardButton(text="❓ Stars qanday olinadi?", callback_data="stars_how_to")],
        ]
    )
    return text, ikb


@dp.message(F.text.in_({"⭐ Balans to'ldirish", "/stars", "/buy"}))
async def btn_stars_shop(message: types.Message, state: FSMContext):
    await state.clear()
    if not await ensure_phone_verified(message, state):
        return
    text, ikb = build_stars_shop_content()
    await message.answer(text, reply_markup=ikb, parse_mode="HTML")


@dp.callback_query(F.data == "open_stars_shop")
async def cb_open_stars_shop(callback: types.CallbackQuery):
    text, ikb = build_stars_shop_content()
    await callback.message.answer(text, reply_markup=ikb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "stars_how_to")
async def cb_stars_how_to(callback: types.CallbackQuery):
    text = (
        "❓ <b>Telegram Stars qanday sotib olinadi?</b>\n\n"
        "1️⃣ Yuqoridan kerakli paketni bosing.\n"
        "2️⃣ Agar hisobingizda Stars bo'lmasa, Telegram o'zi <b>«Buy Stars»</b> oynasini ochadi.\n"
        "3️⃣ O'sha yerdan karta (Visa / Mastercard / Google Pay / Apple Pay) orqali 10 soniyada sotib olib to'laysiz.\n\n"
        "🎁 <i>Bepul yo'li:</i> <b>«👥 Do'stlarni taklif qilish»</b> tugmasi orqali do'stingizni chaqirsangiz, har bir do'st uchun <b>+2 ta bepul 3x4</b> olasiz!"
    )
    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("buy_stars:"))
async def cb_buy_stars(callback: types.CallbackQuery):
    pack_id = callback.data.split(":", 1)[1]
    pack = STARS_PACKAGES.get(pack_id)
    if not pack:
        await callback.answer("Paket topilmadi.", show_alert=True)
        return
    await callback.answer()
    payload = f"stars:{callback.from_user.id}:{pack_id}:{int(time.time())}"
    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=pack["title"],
        description=f"{pack['title']} ({pack['uzs']}) — Tekin Foto Studiya 3x4 balansi",
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=pack["title"], amount=pack["stars"])],
    )


pending_pro_jobs: dict[int, dict] = {}


@dp.message(F.text == "🇺🇸 Hujjat Foto PRO")
async def btn_pro_doc(message: types.Message, state: FSMContext):
    await state.clear()
    if not await ensure_phone_verified(message, state):
        return
    limits = await db.get_daily_limits(message.from_user.id)
    has_limit = limits["photo_3x4_left"] > 0
    suffix = "" if has_limit else " — 10 ⭐"
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🇺🇸 Green Card (600×600 px){suffix}", callback_data="pro_doc:greencard")],
            [InlineKeyboardButton(text=f"🇪🇺 Shengen / Visa (35×45 mm){suffix}", callback_data="pro_doc:visa")],
        ]
    )
    price_note = f" (qolgan limit: <b>{limits['photo_3x4_left']} ta</b>)" if has_limit else " (har biri <b>10 ⭐</b> ≈ 2 500 so'm)"
    await message.answer(
        f"🇺🇸 <b>Hujjat Foto PRO</b>\n\nKerakli hujjat formatini tanlang{price_note}:",
        reply_markup=ikb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pro_doc:"))
async def cb_pro_doc_pick(callback: types.CallbackQuery, state: FSMContext):
    doc_type = callback.data.split(":", 1)[1]
    await state.set_state(UserStates.waiting_for_pro_photo)
    await state.update_data(pro_kind="doc", pro_style=doc_type)
    label = "🇺🇸 Green Card (600×600)" if doc_type == "greencard" else "🇪🇺 Shengen / Visa (35×45 mm)"
    await callback.message.answer(
        f"Tanlandi: <b>{label}</b>\n\nEndi yuzingiz aniq ko'rinadigan rasmingizni yuboring 👇",
        reply_markup=get_back_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message(F.text == "👔 Biznes Portret")
async def btn_business_portrait(message: types.Message, state: FSMContext):
    await state.clear()
    if not await ensure_phone_verified(message, state):
        return
    limits = await db.get_daily_limits(message.from_user.id)
    has_limit = limits["photo_3x4_left"] > 0
    suffix = "" if has_limit else " — 10 ⭐"
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"📸 Studiya (Qora-Kulrang){suffix}", callback_data="pro_port:studio")],
            [InlineKeyboardButton(text=f"🏢 Zamonaviy Ofis (Ko'k){suffix}", callback_data="pro_port:office")],
            [InlineKeyboardButton(text=f"☕ Iliq Studiya{suffix}", callback_data="pro_port:warm")],
        ]
    )
    price_note = f" (qolgan limit: <b>{limits['photo_3x4_left']} ta</b>)" if has_limit else " (<b>10 ⭐</b> ≈ 2 500 so'm)"
    await message.answer(
        f"👔 <b>AI Biznes Portret</b>\n\n"
        f"Oddiy selfingizni studiya chirog'ida olingan professional portretga aylantiramiz{price_note}.\n"
        "Fon uslubini tanlang:",
        reply_markup=ikb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pro_port:"))
async def cb_pro_port_pick(callback: types.CallbackQuery, state: FSMContext):
    style = callback.data.split(":", 1)[1]
    await state.set_state(UserStates.waiting_for_portrait_photo)
    await state.update_data(pro_kind="portrait", pro_style=style)
    await callback.message.answer(
        "Endi rasmingizni yuboring (yuzingiz aniq va yorug' bo'lsa natija juda chiroyli chiqadi) 👇",
        reply_markup=get_back_keyboard(),
    )
    await callback.answer()


@dp.message(UserStates.waiting_for_pro_photo, F.text == "⬅️ Orqaga")
@dp.message(UserStates.waiting_for_portrait_photo, F.text == "⬅️ Orqaga")
async def pro_back_to_menu(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Bosh menyu 👇", reply_markup=get_main_keyboard())


@dp.message(UserStates.waiting_for_pro_photo, F.photo | F.document)
@dp.message(UserStates.waiting_for_portrait_photo, F.photo | F.document)
async def handle_pro_or_portrait_photo(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    if message.photo:
        file_id = message.photo[-1].file_id
        file_ext = ".jpg"
    elif message.document:
        doc = message.document
        ext = os.path.splitext(doc.file_name or "")[1].lower()
        if ext not in ALLOWED_IMAGE_EXTS:
            await message.answer("Faqat JPEG, PNG, WebP yoki HEIC rasm yuboring.")
            return
        file_id = doc.file_id
        file_ext = ext
    else:
        return

    data = await state.get_data()
    pro_kind = data.get("pro_kind", "doc")
    pro_style = data.get("pro_style", "greencard")

    ts = int(time.time() * 1000)
    in_path = os.path.join(TEMP_DIR, f"in_pro_{user_id}_{ts}{file_ext}")
    out_path = os.path.join(TEMP_DIR, f"out_pro_{user_id}_{ts}.png")
    tg_file = await bot.get_file(file_id)
    if (tg_file.file_size or 0) > MAX_FILE_BYTES:
        await message.answer(f"❌ Fayl hajmi {config.MAX_IMAGE_MB} MB dan oshmasligi kerak.")
        return
    await bot.download_file(tg_file.file_path, in_path)

    limits = await db.get_daily_limits(user_id)
    if limits["photo_3x4_left"] > 0:
        await state.clear()
        wait_msg = await message.answer("⏳ Rasmingiz tayyorlanmoqda...")
        try:
            if pro_kind == "doc":
                await asyncio.wait_for(
                    photo_3x4.process_pro_document_photo(in_path, out_path, doc_type=pro_style),
                    timeout=180.0,
                )
                cap = f"✅ Tayyor! ({pro_style.upper()} — 300 dpi)"
            else:
                await asyncio.wait_for(
                    photo_3x4.process_business_portrait(in_path, out_path, style=pro_style),
                    timeout=180.0,
                )
                cap = "✅ Tayyor! AI Biznes Portret (1024×1280 px)"
            await message.answer_document(document=FSInputFile(out_path, filename="pro_rasm.png"), caption=cap, reply_markup=get_main_keyboard())
            await db.consume_3x4_limit(user_id)
        except photo_3x4.PhotoValidationError as ve:
            await message.answer(f"⚠️ {ve}", reply_markup=get_main_keyboard())
        except Exception as e:
            logger.exception(f"PRO processing error user_id={user_id}: {e}")
            await message.answer("Kechirasiz, texnik xatolik yuz berdi.", reply_markup=get_main_keyboard())
        finally:
            try:
                await wait_msg.delete()
            except Exception:
                pass
        return

    pending_pro_jobs[user_id] = {
        "in_path": in_path,
        "out_path": out_path,
        "kind": pro_kind,
        "style": pro_style,
    }
    await state.clear()

    title = "Hujjat Foto PRO" if pro_kind == "doc" else "AI Biznes Portret"
    await bot.send_invoice(
        chat_id=user_id,
        title=title,
        description=f"{title} ({pro_style}) — Limitingiz tugagani uchun 10 ⭐ to'lovdan so'ng tayyorlanadi!",
        payload=f"pro:{user_id}:{pro_kind}:{pro_style}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=10)],
    )


@dp.pre_checkout_query()
async def handle_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    payload = pre_checkout_query.invoice_payload or ""
    if not (payload.startswith("stars:") or payload.startswith("pro:")):
        await pre_checkout_query.answer(ok=False, error_message="Noto'g'ri to'lov ma'lumoti.")
        return
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def handle_successful_payment(message: types.Message):
    sp = message.successful_payment
    if sp.currency != "XTR":
        return
    parts = (sp.invoice_payload or "").split(":")
    if len(parts) >= 4 and parts[0] == "pro":
        user_id = message.from_user.id
        job = pending_pro_jobs.pop(user_id, None)
        if not job or not os.path.exists(job["in_path"]):
            await message.answer("✅ To'lov qabul qilindi! Iltimos, rasmni qaytadan yuboring.", reply_markup=get_main_keyboard())
            return
        wait_msg = await message.answer("⏳ To'lov qabul qilindi! PRO rasmingiz tayyorlanmoqda...")
        try:
            if job["kind"] == "doc":
                await asyncio.wait_for(
                    photo_3x4.process_pro_document_photo(job["in_path"], job["out_path"], doc_type=job["style"]),
                    timeout=180.0,
                )
                cap = f"✅ Tayyor! ({job['style'].upper()} — 300 dpi)"
            else:
                await asyncio.wait_for(
                    photo_3x4.process_business_portrait(job["in_path"], job["out_path"], style=job["style"]),
                    timeout=180.0,
                )
                cap = "✅ Tayyor! AI Biznes Portret (1024×1280 px)"
            await message.answer_document(document=FSInputFile(job["out_path"], filename="pro_rasm.png"), caption=cap, reply_markup=get_main_keyboard())
        except photo_3x4.PhotoValidationError as ve:
            await message.answer(f"⚠️ {ve}", reply_markup=get_main_keyboard())
        except Exception as e:
            logger.exception(f"PRO processing error user_id={user_id}: {e}")
            await message.answer("Kechirasiz, texnik xatolik yuz berdi.", reply_markup=get_main_keyboard())
        finally:
            try:
                await wait_msg.delete()
            except Exception:
                pass
        return

    if len(parts) < 3 or parts[0] != "stars":
        return
    pack_id = parts[2]
    pack = STARS_PACKAGES.get(pack_id)
    if not pack:
        return
    credited = await db.credit_stars_payment(
        user_id=message.from_user.id,
        charge_id=sp.telegram_payment_charge_id,
        stars_amount=sp.total_amount,
        credits_added=pack["credits"],
    )
    if credited:
        await message.answer(
            f"✅ To'lov muvaffaqiyatli qabul qilindi! Balansingizga <b>+{pack['credits']} ta 3x4 rasm</b> qo'shildi.",
            reply_markup=get_main_keyboard(),
            parse_mode="HTML",
        )
    else:
        await message.answer(
            "ℹ️ Bu to'lov allaqachon hisobga olingan.",
            reply_markup=get_main_keyboard(),
        )


# Eski bo'limlar faqat feature flag yoqilganda ulanadi
if config.FEATURE_PAYMENTS or config.FEATURE_LEGACY_AI:
    register_legacy_handlers(dp, bot, TEMP_DIR, user_pending_photos)


# Xizmat bo'lmagan har qanday xabar (matn/stiker/rasm va h.k.)
@dp.message()
async def fallback_message(message: types.Message, state: FSMContext):
    await message.answer(
        "Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
        reply_markup=get_main_keyboard(),
    )


@dp.errors()
async def global_error_handler(event: types.ErrorEvent):
    logger.exception(f"Kutilmagan xatolik: {event.exception}")
    return True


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
            BotCommand(command="profile", description="Profilim va balans"),
            BotCommand(command="referral", description="Do'stlarni taklif qilish"),
            BotCommand(command="help", description="Yordam"),
            BotCommand(command="limit", description="Bugungi tekin limit"),
            BotCommand(command="privacy", description="Maxfiylik siyosati"),
            BotCommand(command="cancel", description="Amalni bekor qilish"),
        ])
    except Exception as e:
        logger.warning(f"Bot buyruqlarini sinxronlashda ogohlantirish: {e}")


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


async def _warmup_models():
    try:
        import time as _t
        t0 = _t.time()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, photo_3x4._get_rembg_session)
        elapsed = round(_t.time() - t0, 1)
        logger.info(f"Rembg modeli xotiraga yuklandi va tayyor! ({elapsed}s)")
    except Exception as e:
        logger.warning(f"Rembg model warmup ogohlantirish: {e}")


async def main():
    await start_web_server()
    await db.init_db()
    await sync_bot_metadata()
    asyncio.create_task(cleanup_expired_temp_files())
    logger.info("U2netp ONNX model warmup boshlanmoqda...")
    await _warmup_models()
    mode = "TEST" if config.USE_TEST_BOT else "PROD"
    logger.info(f"[{mode}] Bot @{config.BOT_USERNAME} polling rejimida ishga tushdi!")
    await dp.start_polling(bot, skip_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
