import asyncio
import logging
import os
import re
from aiogram import Dispatcher, F, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    FSInputFile,
)

import config
import database as db
import ai_service
from states import UserStates, PaymentStates, AdminStates

logger = logging.getLogger(__name__)


def register_legacy_handlers(dp: Dispatcher, bot, temp_dir: str, user_pending_photos: dict):
    """Eski bo'limlarni faqat FEATURE_PAYMENTS yoki FEATURE_LEGACY_AI yoqilganda ulaydi."""
    safe_bot_username = config.BOT_USERNAME.replace("_", "\\_")

    def get_legacy_main_keyboard(is_admin: bool = False):
        kb = [
            [KeyboardButton(text="📸 Rasm yuborish")],
            [KeyboardButton(text="💳 Tariflar va Balans to'ldirish"), KeyboardButton(text="👤 Profilim / Balans")],
            [KeyboardButton(text="🤖 Support AI (Yordamchi)"), KeyboardButton(text="👥 Do'stlarni taklif qilish (+2)")],
            [KeyboardButton(text="ℹ️ Bot haqida")],
        ]
        if is_admin:
            kb.append([KeyboardButton(text="⚙️ Admin Panel")])
        return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

    if config.FEATURE_PAYMENTS:
        def get_tariffs_keyboard():
            kb = [
                [InlineKeyboardButton(text="10 ta rasm — 15 000 so'm", callback_data="buy:pack_10:15000:10")],
                [InlineKeyboardButton(text="30 ta rasm — 35 000 so'm", callback_data="buy:pack_30:35000:30")],
                [InlineKeyboardButton(text="100 ta rasm — 75 000 so'm", callback_data="buy:pack_100:75000:100")],
            ]
            return InlineKeyboardMarkup(inline_keyboard=kb)

        @dp.message(F.text == "💳 Tariflar va Balans to'ldirish")
        async def btn_tariffs(message: types.Message):
            text = (
                "💳 **Balansni to'ldirish va Tariflar:**\n\n"
                "• **10 ta rasm** — 15 000 so'm\n"
                "• **30 ta rasm** — 35 000 so'm\n"
                "• **100 ta rasm** — 75 000 so'm\n"
            )
            await message.answer(text, reply_markup=get_tariffs_keyboard(), parse_mode="Markdown")

        @dp.callback_query(F.data.startswith("buy:"))
        async def process_buy_tariff(callback: types.CallbackQuery, state: FSMContext):
            _, pack_code, amount, credits = callback.data.split(":")
            card_number = await db.get_setting("card_number", "8600 0000 0000 0000")
            card_holder = await db.get_setting("card_holder", "XOTIRA AI ADMIN")
            await state.set_state(PaymentStates.waiting_for_receipt)
            await state.update_data(package_name=pack_code, amount=int(amount), credits=int(credits))
            await callback.message.edit_text(
                f"📋 Paket: +{credits} ta\n💵 Summa: `{int(amount):,}` so'm\n💳 Karta: `{card_number}` ({card_holder})\n"
                "To'lov chekini yuboring.",
                parse_mode="Markdown",
            )

        @dp.message(PaymentStates.waiting_for_receipt, F.photo | F.document)
        async def handle_payment_receipt(message: types.Message, state: FSMContext):
            data = await state.get_data()
            file_id = message.photo[-1].file_id if message.photo else message.document.file_id
            payment_id = await db.create_payment(
                message.from_user.id,
                data.get("package_name", "Standart"),
                data.get("amount", 0),
                data.get("credits", 0),
                file_id,
            )
            await state.clear()
            await message.answer(f"✅ Chek qabul qilindi (#{payment_id}).")

    if config.FEATURE_LEGACY_AI:
        action_names = {
            "enhance": "✨ HD Tiniqlashtirish",
            "colorize": "🎨 Rangli qilish",
            "remove_bg": "🖼 Fonni o'chirish (PNG)",
            "passport": "👔 3x4 Hujjatga rasm",
            "cartoon": "🎭 Anime / Art stili",
            "animate": "👀 Jonli harakat (GIF)",
        }

        @dp.message(F.text.in_(["🤖 Support AI (Yordamchi)", "🤖 Support AI", "/support", "🤖 AI Yordamchi"]))
        async def btn_support_ai(message: types.Message, state: FSMContext):
            await state.set_state(UserStates.waiting_for_ai_support)
            await message.answer("🤖 Support AI faol. Savolingizni yozing.")

        @dp.message(UserStates.waiting_for_ai_support)
        async def process_ai_support_chat(message: types.Message, state: FSMContext):
            if message.text in ["⬅️ Asosiy menyu", "/cancel", "/start"]:
                await state.clear()
                return
            reply = await ai_service.ask_gemini_ai(message.text or "", user_id=message.from_user.id)
            clean_reply = re.sub(r"https?://\S+", "", reply).strip()
            await message.answer(clean_reply)

        @dp.callback_query(F.data.func(lambda d: any(d.startswith(f"{k}:") for k in action_names.keys())))
        async def process_photo_action(callback: types.CallbackQuery):
            action, photo_id = callback.data.split(":")
            input_path = user_pending_photos.get(photo_id)
            if not input_path or not os.path.exists(input_path):
                await callback.answer("⚠️ Surat muddati o'tib ketgan!", show_alert=True)
                return
            user_id = callback.from_user.id
            ext = ".png" if action == "remove_bg" else (".gif" if action == "animate" else ".jpg")
            output_path = os.path.join(temp_dir, f"result_{action}_{photo_id}{ext}")
            try:
                if action == "enhance":
                    await ai_service.enhance_image(input_path, output_path)
                elif action == "colorize":
                    await ai_service.colorize_image(input_path, output_path)
                elif action == "remove_bg":
                    await ai_service.remove_bg(input_path, output_path)
                elif action == "passport":
                    await ai_service.passport_3x4(input_path, output_path, wear_suit=True)
                elif action == "cartoon":
                    await ai_service.cartoonize_image(input_path, output_path)
                elif action == "animate":
                    await ai_service.animate_motion(input_path, output_path)
                await bot.send_photo(chat_id=user_id, photo=FSInputFile(output_path), caption=f"✅ {safe_bot_username}")
            except Exception as e:
                logger.error(f"Legacy action error ({action}): {e}")
            finally:
                user_pending_photos.pop(photo_id, None)
