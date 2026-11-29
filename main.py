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
    KeyboardButton,
    ReplyKeyboardMarkup,
)

import config
import database as db
import photo_3x4
from security import RateLimitMiddleware, heavy_rate_limiter
from states import UserStates
from invite_handlers import register_invite_handlers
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
        [KeyboardButton(text="💌 To'y taklifnomasi"), KeyboardButton(text="🪪 3x4 hujjat foto")],
        [KeyboardButton(text="👤 Profilim / Balans"), KeyboardButton(text="👥 Do'stlarni taklif qilish")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def get_contact_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Telefon raqamni yuborish", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


async def ensure_phone_verified(message: types.Message, state: FSMContext) -> bool:
    user = await db.get_user(message.from_user.id)
    if not user or not user.get("phone_number"):
        greeting = format_start_greeting(message.from_user.full_name, message.from_user.first_name)
        await state.set_state(UserStates.waiting_for_phone)
        await message.answer(
            f"{greeting}\n"
            "Botdan foydalanishni boshlash uchun quyidagi tugmani bosib, telefon raqamingizni tasdiqlang 👇",
            reply_markup=get_contact_keyboard(),
        )
        return False
    return True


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
    if not await ensure_phone_verified(message, state):
        return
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

    if not user.get("phone_number"):
        greeting = format_start_greeting(full_name, message.from_user.first_name)
        await state.set_state(UserStates.waiting_for_phone)
        await message.answer(
            f"{greeting}\n"
            "Tekin Foto Studiyaga xush kelibsiz! Ro'yxatdan o'tish va botga kirish uchun "
            "quyidagi tugmani bosib telefon raqamingizni tasdiqlang 👇",
            reply_markup=get_contact_keyboard(),
        )
        return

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
        f"Bugungi tekin limitingiz: taklifnoma {limits['invite_left']} ta, 3x4 {limits['photo_3x4_left']} ta.\n"
        "👇 Tanlang:",
        reply_markup=get_main_keyboard(),
    )


@dp.message(UserStates.waiting_for_phone)
async def handle_waiting_phone_other(message: types.Message):
    await message.answer(
        "📱 Davom etish uchun pastdagi «📱 Telefon raqamni yuborish» tugmasini bosing 👇",
        reply_markup=get_contact_keyboard(),
    )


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
        "Telefon raqamingiz faqat ro'yxatdan o'tish va soxta akkauntlardan himoya uchun saqlanadi, uchinchi shaxslarga berilmaydi. "
        "Rasmlar tashqi AI'ga yuborilmaydi (3x4 qurilmamizda qayta ishlanadi).",
        reply_markup=get_main_keyboard(),
    )


@dp.message(Command("limit"))
async def cmd_limit(message: types.Message, state: FSMContext):
    if not await ensure_phone_verified(message, state):
        return
    limits = await db.get_daily_limits(message.from_user.id)
    a = limits["invite_left"]
    b = limits["photo_3x4_left"]
    if a == 0 and b == 0:
        text = (
            "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
            "Hoziroq ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasidan foydalaning."
        )
    else:
        text = (
            f"Bugungi qolgan limit: taklifnoma {a}, 3x4 {b}. "
            "Yangilanish: ertaga 00:00 (Toshkent). Ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasidan foydalaning."
        )
    await message.answer(text, reply_markup=get_main_keyboard())


@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    stats = await db.get_v2_stats()
    warn = ""
    if stats["cap_reached"]:
        warn = "\n\n⚠️ OGOHLANTIRISH: Global kunlik xarajat chegarasi (CAP) to'ldi!"
    elif stats["global_cap"] > 0 and stats["global_used_today"] >= stats["global_cap"] * 0.8:
        warn = "\n\n⚠️ OGOHLANTIRISH: Global kunlik chegara 80% dan oshdi!"
    text = (
        f"📊 Statistika ({stats['date_uz']}, Toshkent):\n\n"
        f"👥 Jami foydalanuvchilar: {stats['total_users']}\n"
        f"💌 Bugungi taklifnomalar: {stats['invite_today']}\n"
        f"🪪 Bugungi 3x4 rasmlar: {stats['photo_3x4_today']}\n"
        f"📈 Global kunlik limit: {stats['global_used_today']} / {stats['global_cap']}\n"
        f"🎁 Tasdiqlangan referral bonuslar: {stats['total_ref_rewards']}{warn}"
    )
    await message.answer(text)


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
                timeout=90.0,
            )
            final_caption = "Kostyum raqamli qo'yilgan. Rasmiy hujjatlar uchun Oddiy 3x4 dan foydalaning."
        else:
            await asyncio.wait_for(
                photo_3x4.process_3x4_photo(input_path, single_png, sheet_png, sheet_pdf, bg_key=bg_key),
                timeout=90.0,
            )
            final_caption = (
                "Chop etishga tayyor. Foto-ustaxonada 10x15 sm qog'ozga 100% o'lchamda chop eting. "
                "Rasmiy hujjat talablari idora bo'yicha farq qiladi, topshiriladigan joyni tekshiring."
            )

        # Natijani yuborish (avval barchasi yuboriladi, keyin limit yechiladi)
        await message.answer_document(
            document=FSInputFile(single_png, filename="3x4_rasm.png"),
            caption="🪪 3x4 hujjat foto (354×472 px, 300 dpi)",
        )
        await message.answer_photo(
            photo=FSInputFile(sheet_png),
            caption="📄 9 talik 10×15 sm varaq (PNG)",
        )
        await message.answer_document(
            document=FSInputFile(sheet_pdf, filename="3x4_10x15_chop.pdf"),
            caption=final_caption,
            reply_markup=get_3x4_retry_keyboard(),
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
                f"Kechirasiz, xatolik yuz berdi ({type(e).__name__}). Limitingiz yechilmadi, qayta urinib ko'ring."
            )
        except Exception:
            await message.answer(
                f"Kechirasiz, xatolik yuz berdi ({type(e).__name__}). Limitingiz yechilmadi, qayta urinib ko'ring."
            )
    finally:
        processing_3x4_users.discard(user_id)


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
        "📸 Tekin Foto Studiya botida to'y taklifnomasi va 3x4 rasmlarni bepul tayyorlang!\n\n"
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
    if raw_phone:
        phone = raw_phone if raw_phone.startswith("+") else f"+{raw_phone}"
    else:
        phone = "Biriktirilmagan"

    text = (
        "👤 <b>Sizning profilingiz:</b>\n\n"
        f"🆔 <b>ID:</b> <code>{prof['user_id']}</code>\n"
        f"📱 <b>Telefon:</b> <code>{phone}</code>\n"
        f"⚡ <b>Mavjud balansingiz:</b> <b>{prof['total_balance']} ta rasm</b>\n"
        f"   ├ 💌 Taklifnoma: <b>{prof['invite_left']} ta</b>\n"
        f"   └ 🪪 3x4 foto: <b>{prof['photo_3x4_left']} ta</b>\n"
        f"🖼 <b>Ishlov berilgan jami rasmlar:</b> <b>{prof['total_processed']} ta</b>\n"
        f"👥 <b>Taklif qilgan do'stlaringiz:</b> <b>{prof['referred_friends']} ta</b>\n\n"
        "💳 <i>Balansni to'ldirish uchun <b>«👥 Do'stlarni taklif qilish»</b> tugmasidan foydalaning.</i>"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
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


# Taklifnoma dvigateli handlerlari
register_invite_handlers(dp, bot, TEMP_DIR, get_main_keyboard)

# Eski bo'limlar faqat feature flag yoqilganda ulanadi
if config.FEATURE_PAYMENTS or config.FEATURE_LEGACY_AI:
    register_legacy_handlers(dp, bot, TEMP_DIR, user_pending_photos)


# Xizmat bo'lmagan har qanday xabar (matn/stiker/rasm va h.k.)
@dp.message()
async def fallback_message(message: types.Message, state: FSMContext):
    if not await ensure_phone_verified(message, state):
        return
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
            BotCommand(command="profile", description="Profilim va balans"),
            BotCommand(command="referral", description="Do'stlarni taklif qilish"),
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


async def _warmup_models():
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, photo_3x4._get_rembg_session)
        logger.info("Rembg modeli xotiraga yuklandi va tayyor!")
    except Exception as e:
        logger.warning(f"Rembg model warmup ogohlantirish: {e}")


async def main():
    await db.init_db()
    await sync_bot_metadata()
    asyncio.create_task(cleanup_expired_temp_files())
    asyncio.create_task(_warmup_models())
    await start_web_server()
    mode = "TEST" if config.USE_TEST_BOT else "PROD"
    logger.info(f"[{mode}] Bot @{config.BOT_USERNAME} polling rejimida ishga tushdi!")
    await dp.start_polling(bot, skip_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
