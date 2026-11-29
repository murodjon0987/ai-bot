import asyncio
import json
import logging
import os
import time
from aiogram import Dispatcher, F, types
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

import config
import database as db
import invite_engine
from security import heavy_rate_limiter
from states import InviteStates

logger = logging.getLogger(__name__)


def _back_kb(extra_btn: str | None = None) -> ReplyKeyboardMarkup:
    rows = []
    if extra_btn:
        rows.append([KeyboardButton(text=extra_btn)])
    rows.append([KeyboardButton(text="⬅️ Orqaga")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def _invite_text_kb() -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="1️⃣ Ota-onalar nomidan")],
        [KeyboardButton(text="2️⃣ Kelin-kuyov nomidan")],
        [KeyboardButton(text="3️⃣ Qisqa taklif")],
        [KeyboardButton(text="⬅️ Orqaga")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def _categories_inline() -> InlineKeyboardMarkup:
    cats = invite_engine.get_categories()
    rows = []
    for i in range(0, len(cats), 2):
        row = [
            InlineKeyboardButton(text=c["label"], callback_data=f"inv_cat:{c['id']}")
            for c in cats[i : i + 2]
        ]
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _size_inline() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📱 Story 9:16", callback_data="inv_size:story"),
                InlineKeyboardButton(text="🖼 Post 4:5", callback_data="inv_size:post"),
            ],
            [InlineKeyboardButton(text="🖨 Chop A5 PDF", callback_data="inv_size:pdf")],
        ]
    )


def _result_inline(inv_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Matnni o'zgartirish", callback_data=f"inv_edit:{inv_id}"),
                InlineKeyboardButton(text="🎨 Boshqa uslub", callback_data=f"inv_restyle:{inv_id}"),
            ],
            [InlineKeyboardButton(text="📤 Ulashish", callback_data=f"inv_share:{inv_id}")],
        ]
    )


def _edit_fields_inline(inv_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Kuyov ismi", callback_data=f"inv_ef:{inv_id}:groom"),
                InlineKeyboardButton(text="Kelin ismi", callback_data=f"inv_ef:{inv_id}:bride"),
            ],
            [
                InlineKeyboardButton(text="Sana", callback_data=f"inv_ef:{inv_id}:date"),
                InlineKeyboardButton(text="Vaqt", callback_data=f"inv_ef:{inv_id}:time"),
            ],
            [
                InlineKeyboardButton(text="Manzil", callback_data=f"inv_ef:{inv_id}:address"),
                InlineKeyboardButton(text="Taklif matni", callback_data=f"inv_ef:{inv_id}:invite_text"),
            ],
            [InlineKeyboardButton(text="Telefon", callback_data=f"inv_ef:{inv_id}:phone")],
        ]
    )


def register_invite_handlers(dp: Dispatcher, bot, temp_dir: str, main_kb_fn):
    async def _send_rendered_invitation(
        target_msg: types.Message,
        user_id: int,
        template_id: str,
        payload: dict,
        size_type: str,
        inv_id: int | None = None,
        increment_edit: bool = False,
    ) -> int:
        ts = int(time.time() * 1000)
        ext = "pdf" if size_type == "pdf" else "png"
        out_path = os.path.join(temp_dir, f"invite_{user_id}_{ts}.{ext}")

        await asyncio.wait_for(
            invite_engine.render_invitation(template_id, payload, size_type, out_path),
            timeout=30.0,
        )

        is_new = inv_id is None
        if is_new:
            inv_id = await db.create_invitation(
                user_id, template_id, json.dumps(payload, ensure_ascii=False), size_type
            )
        else:
            await db.update_invitation(
                inv_id,
                template_id,
                json.dumps(payload, ensure_ascii=False),
                size_type,
                increment_edit=increment_edit,
            )

        caption = "💌 Taklifnomangiz tayyor!"
        if size_type == "pdf":
            await target_msg.answer_document(
                document=FSInputFile(out_path, filename="taklifnoma_A5.pdf"),
                caption=caption,
                reply_markup=_result_inline(inv_id),
            )
        else:
            await target_msg.answer_photo(
                photo=FSInputFile(out_path),
                caption=caption,
                reply_markup=_result_inline(inv_id),
            )
            await target_msg.answer_document(
                document=FSInputFile(out_path, filename=f"taklifnoma_{size_type}.png"),
                caption="Yuqori sifatli PNG fayl",
                reply_markup=main_kb_fn(),
            )
            if is_new:
                await db.consume_invite_limit(user_id)
                inviter_id = await db.complete_referral_if_eligible(user_id)
                if inviter_id:
                    try:
                        await bot.send_message(
                            inviter_id,
                            "🎁 Siz taklif qilgan do'stingiz birinchi natijasini oldi! Sizga +1 bepul limit berildi.",
                        )
                    except Exception:
                        pass
            return inv_id

        if is_new:
            await db.consume_invite_limit(user_id)
            inviter_id = await db.complete_referral_if_eligible(user_id)
            if inviter_id:
                try:
                    await bot.send_message(
                        inviter_id,
                        "🎁 Siz taklif qilgan do'stingiz birinchi natijasini oldi! Sizga +1 bepul limit berildi.",
                    )
                except Exception:
                    pass
        await target_msg.answer("Tayyor! 👇", reply_markup=main_kb_fn())
        return inv_id

    @dp.message(F.text == "💌 To'y taklifnomasi")
    async def btn_wedding_invite(message: types.Message, state: FSMContext):
        if await db.is_global_cap_reached():
            await state.clear()
            await message.answer(
                "Bugungi limit tugadi, ertaga qayting.",
                reply_markup=main_kb_fn(),
            )
            return
        limits = await db.get_daily_limits(message.from_user.id)
        if limits["invite_left"] <= 0:
            await state.clear()
            await message.answer(
                "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
                "Hoziroq ko'proq olish uchun 🎁 Limit olish tugmasini bosing.",
                reply_markup=main_kb_fn(),
            )
            return

        await state.clear()
        await state.set_state(InviteStates.choosing_template)
        await message.answer(
            "💌 To'y taklifnomasi uchun uslub (kategoriya) tanlang:",
            reply_markup=_categories_inline(),
        )

    @dp.callback_query(F.data.startswith("inv_cat:"))
    async def cb_choose_category(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        cat_id = callback.data.split(":")[1]
        templates = invite_engine.get_templates_by_category(cat_id)
        if not templates:
            await callback.message.answer("Bu kategoriyada shablon topilmadi.")
            return

        media = []
        buttons = []
        for idx, t in enumerate(templates[:4], start=1):
            p_abs = os.path.join(invite_engine.BASE_DIR, t["preview_path"])
            if os.path.exists(p_abs):
                cap = f"{idx}. {t['nom']}" if idx == 1 else None
                media.append(InputMediaPhoto(media=FSInputFile(p_abs), caption=cap))
            buttons.append([InlineKeyboardButton(text=f"{idx}. {t['nom']}", callback_data=f"inv_tpl:{t['id']}")])

        buttons.append([InlineKeyboardButton(text="⬅️ Kategoriyalarga qaytish", callback_data="inv_cats_back")])
        if media:
            await callback.message.answer_media_group(media=media)
        await callback.message.answer(
            "Yoqqan shablonni tanlang:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )

    @dp.callback_query(F.data == "inv_cats_back")
    async def cb_back_to_categories(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        await callback.message.answer(
            "💌 Uslub (kategoriya) tanlang:",
            reply_markup=_categories_inline(),
        )

    @dp.callback_query(F.data.startswith("inv_tpl:"))
    async def cb_pick_template(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        tpl_id = callback.data.split(":")[1]
        data = await state.get_data()

        # Agar "Boshqa uslub" orqali tahrirlanayotgan bo'lsa
        restyle_inv_id = data.get("restyle_inv_id")
        if restyle_inv_id:
            inv = await db.get_invitation(restyle_inv_id)
            if not inv or inv["user_id"] != callback.from_user.id:
                await state.clear()
                return
            if inv["edit_count"] >= config.INVITE_MAX_EDITS:
                await state.clear()
                await callback.message.answer(
                    f"Bir taklifnoma uchun tahrirlash limiti ({config.INVITE_MAX_EDITS} marta) tugadi.",
                    reply_markup=main_kb_fn(),
                )
                return
            payload = json.loads(inv["payload_json"])
            await state.clear()
            await _send_rendered_invitation(
                callback.message,
                callback.from_user.id,
                tpl_id,
                payload,
                inv["size_type"],
                inv_id=restyle_inv_id,
                increment_edit=True,
            )
            return

        await state.update_data(template_id=tpl_id)
        await state.set_state(InviteStates.entering_groom)
        await callback.message.answer(
            "1/7. Kuyovning ismini yozing (masalan: O'ktam):",
            reply_markup=_back_kb(),
        )

    @dp.message(InviteStates.choosing_template, F.text == "⬅️ Orqaga")
    async def step_template_back(message: types.Message, state: FSMContext):
        await state.clear()
        await message.answer(
            "Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
            reply_markup=main_kb_fn(),
        )

    @dp.message(InviteStates.entering_groom, F.text)
    async def step_groom(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.choosing_template)
            await message.answer("💌 Uslub tanlang:", reply_markup=_categories_inline())
            return
        await state.update_data(groom=message.text.strip())
        await state.set_state(InviteStates.entering_bride)
        await message.answer("2/7. Kelinning ismini yozing (masalan: Sa'diya):", reply_markup=_back_kb())

    @dp.message(InviteStates.entering_bride, F.text)
    async def step_bride(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_groom)
            await message.answer("1/7. Kuyovning ismini yozing:", reply_markup=_back_kb())
            return
        await state.update_data(bride=message.text.strip())
        await state.set_state(InviteStates.entering_date)
        await message.answer(
            "3/7. To'y sanasini kun.oy.yil ko'rinishida yozing (masalan: 15.06.2027):",
            reply_markup=_back_kb(),
        )

    @dp.message(InviteStates.entering_date, F.text)
    async def step_date(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_bride)
            await message.answer("2/7. Kelinning ismini yozing:", reply_markup=_back_kb())
            return
        formatted = invite_engine.parse_and_format_wedding_date(message.text)
        if not formatted:
            await message.answer(
                "⚠️ Sana noto'g'ri. Iltimos, kun.oy.yil ko'rinishida yozing (masalan: 15.06.2027):",
                reply_markup=_back_kb(),
            )
            return
        await state.update_data(date=formatted)
        await state.set_state(InviteStates.entering_time)
        await message.answer("4/7. To'y vaqtini yozing (masalan: 18:00):", reply_markup=_back_kb())

    @dp.message(InviteStates.entering_time, F.text)
    async def step_time(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_date)
            await message.answer("3/7. To'y sanasini yozing (15.06.2027):", reply_markup=_back_kb())
            return
        await state.update_data(time=message.text.strip())
        await state.set_state(InviteStates.entering_address)
        await message.answer(
            "5/7. Manzilni yozing (to'yxona nomi va shahar):",
            reply_markup=_back_kb(),
        )

    @dp.message(InviteStates.entering_address, F.text)
    async def step_address(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_time)
            await message.answer("4/7. To'y vaqtini yozing (masalan: 18:00):", reply_markup=_back_kb())
            return
        await state.update_data(address=message.text.strip())
        await state.set_state(InviteStates.entering_text)
        await message.answer(
            "6/7. Taklif matnini tanlang yoki o'zingiz yozib yuboring:",
            reply_markup=_invite_text_kb(),
        )

    @dp.message(InviteStates.entering_text, F.text)
    async def step_text(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_address)
            await message.answer("5/7. Manzilni yozing:", reply_markup=_back_kb())
            return
        data = await state.get_data()
        kuyov = data.get("groom", "")
        kelin = data.get("bride", "")
        txt = message.text.strip()
        if txt == "1️⃣ Ota-onalar nomidan":
            txt = f"Hurmatli mehmon! Farzandlarimiz {kuyov} va {kelin}ning nikoh to'yiga sizni taklif etamiz. Sizni kutamiz!"
        elif txt == "2️⃣ Kelin-kuyov nomidan":
            txt = f"Hayotimizning eng baxtli kunini siz bilan baham ko'rmoqchimiz. {kuyov} va {kelin} nikoh to'yiga sizni taklif qilamiz."
        elif txt == "3️⃣ Qisqa taklif":
            txt = f"{kuyov} va {kelin} to'yiga taklif!"

        await state.update_data(invite_text=txt)
        await state.set_state(InviteStates.entering_phone)
        await message.answer(
            "7/7. Aloqa uchun telefon raqami (ixtiyoriy):",
            reply_markup=_back_kb("O'tkazib yuborish"),
        )

    @dp.message(InviteStates.entering_phone, F.text)
    async def step_phone(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.set_state(InviteStates.entering_text)
            await message.answer("6/7. Taklif matnini tanlang yoki yozing:", reply_markup=_invite_text_kb())
            return
        phone = "" if message.text == "O'tkazib yuborish" else message.text.strip()
        await state.update_data(phone=phone)
        await state.set_state(InviteStates.choosing_size)
        await message.answer("O'lchamni tanlang:", reply_markup=_size_inline())

    @dp.message(InviteStates.choosing_size, F.text == "⬅️ Orqaga")
    async def step_size_back(message: types.Message, state: FSMContext):
        await state.set_state(InviteStates.entering_phone)
        await message.answer(
            "7/7. Aloqa uchun telefon raqami (ixtiyoriy):",
            reply_markup=_back_kb("O'tkazib yuborish"),
        )

    @dp.callback_query(InviteStates.choosing_size, F.data.startswith("inv_size:"))
    async def cb_choose_size(callback: types.CallbackQuery, state: FSMContext):
        if not heavy_rate_limiter.allow(callback.from_user.id):
            await callback.answer(
                "⏳ Juda tez so'rov yuboryapsiz. 1 daqiqadan so'ng qayta urinib ko'ring.",
                show_alert=True,
            )
            return
        await callback.answer()
        size_type = callback.data.split(":")[1]
        user_id = callback.from_user.id

        limits = await db.get_daily_limits(user_id)
        if limits["invite_left"] <= 0:
            await state.clear()
            await callback.message.answer(
                "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. "
                "Hoziroq ko'proq olish uchun 🎁 Limit olish tugmasini bosing.",
                reply_markup=main_kb_fn(),
            )
            return

        data = await state.get_data()
        tpl_id = data.get("template_id", "milliy_1")
        payload = {
            "groom": data.get("groom", ""),
            "bride": data.get("bride", ""),
            "date": data.get("date", ""),
            "time": data.get("time", ""),
            "address": data.get("address", ""),
            "invite_text": data.get("invite_text", ""),
            "phone": data.get("phone", ""),
        }
        wait_msg = await callback.message.answer("⏳ Taklifnoma tayyorlanmoqda...")
        try:
            await _send_rendered_invitation(
                callback.message, user_id, tpl_id, payload, size_type, inv_id=None
            )
            await state.clear()
        except Exception as e:
            logger.error(f"Invite render error: {type(e).__name__}")
            await callback.message.answer(
                "Kechirasiz, bu safar chiqmadi. Limitingiz yechilmadi, qayta urinib ko'ring.",
                reply_markup=main_kb_fn(),
            )
        finally:
            try:
                await wait_msg.delete()
            except Exception:
                pass

    @dp.callback_query(F.data.startswith("inv_edit:"))
    async def cb_edit_invite(callback: types.CallbackQuery):
        await callback.answer()
        inv_id = int(callback.data.split(":")[1])
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id:
            return
        if inv["edit_count"] >= config.INVITE_MAX_EDITS:
            await callback.message.answer(
                f"Bir taklifnoma uchun tahrirlash limiti ({config.INVITE_MAX_EDITS} marta) tugadi."
            )
            return
        await callback.message.answer(
            f"Qaysi maydonni o'zgartiramiz? (Qolgan tahrir: {config.INVITE_MAX_EDITS - inv['edit_count']} marta)",
            reply_markup=_edit_fields_inline(inv_id),
        )

    @dp.callback_query(F.data.startswith("inv_ef:"))
    async def cb_pick_edit_field(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        _, inv_id_s, field = callback.data.split(":")
        inv_id = int(inv_id_s)
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id:
            return
        await state.set_state(InviteStates.editing_field)
        await state.update_data(edit_inv_id=inv_id, edit_field=field)
        labels = {
            "groom": "Yangi kuyov ismini yozing:",
            "bride": "Yangi kelin ismini yozing:",
            "date": "Yangi sanani yozing (kun.oy.yil):",
            "time": "Yangi vaqtni yozing:",
            "address": "Yangi manzilni yozing:",
            "invite_text": "Yangi taklif matnini yozing:",
            "phone": "Yangi telefon raqamini yozing (o'chirish uchun 'yoq' deng):",
        }
        await callback.message.answer(labels.get(field, "Yangi qiymatni yozing:"), reply_markup=_back_kb())

    @dp.message(InviteStates.editing_field, F.text)
    async def step_apply_edit(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.clear()
            await message.answer("Tahrirlash bekor qilindi.", reply_markup=main_kb_fn())
            return
        data = await state.get_data()
        inv_id = data["edit_inv_id"]
        field = data["edit_field"]
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != message.from_user.id:
            await state.clear()
            return

        val = message.text.strip()
        if field == "date":
            fmt = invite_engine.parse_and_format_wedding_date(val)
            if not fmt:
                await message.answer("⚠️ Sana noto'g'ri (masalan: 15.06.2027):")
                return
            val = fmt
        elif field == "phone" and val.lower() in ("yoq", "yo'q", "-"):
            val = ""

        payload = json.loads(inv["payload_json"])
        payload[field] = val
        await state.clear()
        await _send_rendered_invitation(
            message,
            message.from_user.id,
            inv["template_id"],
            payload,
            inv["size_type"],
            inv_id=inv_id,
            increment_edit=True,
        )

    @dp.callback_query(F.data.startswith("inv_restyle:"))
    async def cb_restyle_invite(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        inv_id = int(callback.data.split(":")[1])
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id:
            return
        if inv["edit_count"] >= config.INVITE_MAX_EDITS:
            await callback.message.answer(
                f"Bir taklifnoma uchun tahrirlash limiti ({config.INVITE_MAX_EDITS} marta) tugadi."
            )
            return
        await state.set_state(InviteStates.choosing_template)
        await state.update_data(restyle_inv_id=inv_id)
        await callback.message.answer("🎨 Yangi uslub (kategoriya) tanlang:", reply_markup=_categories_inline())

    @dp.callback_query(F.data.startswith("inv_share:"))
    async def cb_share_invite(callback: types.CallbackQuery):
        await callback.answer()
        await callback.message.answer(
            "📤 Yuqoridagi tayyor taklifnomani «Forward / Ulashish» tugmasi orqali yaqinlaringizga yuborishingiz mumkin!"
        )
