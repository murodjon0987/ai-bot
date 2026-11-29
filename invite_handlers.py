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


def _nav_kb(extra_rows: list[list[str]] | None = None) -> ReplyKeyboardMarkup:
    rows = []
    if extra_rows:
        for r in extra_rows:
            rows.append([KeyboardButton(text=txt) for txt in r])
    rows.append([KeyboardButton(text="⬅️ Orqaga"), KeyboardButton(text="❌ Bekor qilish")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def _sizes_kb(selected: list[str]) -> InlineKeyboardMarkup:
    labels = [
        ("story", "📱 Story 9:16"),
        ("post", "🖼 Post 4:5"),
        ("square", "🟦 Kvadrat 1:1"),
        ("a5", "🖨 Chop A5 (PDF+PNG)"),
    ]
    rows = []
    for i in range(0, len(labels), 2):
        row = []
        for code, lbl in labels[i : i + 2]:
            mark = "✅ " if code in selected else ""
            row.append(InlineKeyboardButton(text=f"{mark}{lbl}", callback_data=f"inv_sz_tog:{code}"))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="📤 Tanlanganlarni yuborish", callback_data="inv_sz_send")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _result_inline(inv_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Ismlarni", callback_data=f"inv_ef:{inv_id}:names"),
                InlineKeyboardButton(text="📅 Sana/vaqtni", callback_data=f"inv_ef:{inv_id}:datetime"),
            ],
            [
                InlineKeyboardButton(text="📍 Manzilni", callback_data=f"inv_ef:{inv_id}:address"),
                InlineKeyboardButton(text="🎨 Boshqa shablon", callback_data=f"inv_restyle:{inv_id}"),
            ],
            [InlineKeyboardButton(text="📐 Boshqa o'lcham", callback_data=f"inv_resize:{inv_id}")],
        ]
    )


def register_invite_handlers(dp: Dispatcher, bot, temp_dir: str, main_kb_fn):
    # Global bekor qilish tugmasi barcha InviteStates qadamlarida ishlaydi
    @dp.message(F.text == "❌ Bekor qilish")
    async def global_cancel_btn(message: types.Message, state: FSMContext):
        await state.clear()
        await message.answer(
            "Bekor qilindi. Boshlash uchun pastdagi tugmalardan birini tanlang 👇",
            reply_markup=main_kb_fn(),
        )

    async def _ask_step_1(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_1_event_type)
        await msg.answer(
            "1/10. Tadbir turini tanlang:",
            reply_markup=_nav_kb([["Nikoh to'yi", "Fotiha to'yi"], ["Sunnat to'yi", "Beshik to'yi"]]),
        )

    async def _ask_step_2(msg: types.Message, state: FSMContext):
        data = await state.get_data()
        ev = invite_engine.load_texts_uz()["events"][data["event_type"]]
        await state.set_state(InviteStates.step_2_names)
        prompt = "2/10. Kuyovning ismini yozing (2–30 belgi):" if ev["two_names"] else "2/10. Bola ismini yozing (2–30 belgi):"
        await msg.answer(prompt, reply_markup=_nav_kb())

    async def _ask_step_3(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_3_on_behalf)
        await msg.answer(
            "3/10. Taklifnoma kimning nomidan yoziladi?",
            reply_markup=_nav_kb([["Ota-onalar nomidan", "Kelin-kuyov nomidan"]]),
        )

    async def _ask_step_4(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_4_date)
        await msg.answer(
            "4/10. To'y sanasini yozing (masalan: 15.06.2027 yoki 15 iyun 2027):",
            reply_markup=_nav_kb(),
        )

    async def _ask_step_5(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_5_time)
        await msg.answer(
            "5/10. Asosiy vaqtni HH:MM formatida yozing (masalan: 18:00):",
            reply_markup=_nav_kb(),
        )

    async def _ask_step_6(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_6_venue)
        await msg.answer("6/10. To'yxona nomini yozing:", reply_markup=_nav_kb())

    async def _ask_step_7(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_7_address)
        await msg.answer("7/10. Manzilni yozing (shahar, ko'cha):", reply_markup=_nav_kb())

    async def _ask_step_8(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_8_map_url)
        await msg.answer(
            "8/10. Google Maps yoki Yandex Maps havolasini yuboring (QR kod uchun, ixtiyoriy):",
            reply_markup=_nav_kb([["O'tkazib yuborish"]]),
        )

    async def _ask_step_9(msg: types.Message, state: FSMContext):
        await state.set_state(InviteStates.step_9_phone)
        await msg.answer(
            "9/10. Aloqa telefoni (+998..., ko'pi bilan 2 ta, ixtiyoriy):",
            reply_markup=_nav_kb([["O'tkazib yuborish"]]),
        )

    async def _ask_step_10(msg: types.Message, state: FSMContext):
        data = await state.get_data()
        ev = invite_engine.load_texts_uz()["events"][data["event_type"]]
        variants = ev["texts"]
        names_str = f"{data['groom']} va {data['bride']}" if data.get("bride") else data["groom"]
        preview_list = "\n\n".join(
            f"{i}. {v.format(names=names_str)}" for i, v in enumerate(variants, start=1)
        )
        btns = [[f"Variant {i}" for i in range(1, min(len(variants), 3) + 1)]]
        if len(variants) > 3:
            btns.append([f"Variant {i}" for i in range(4, len(variants) + 1)])
        btns.append(["✍️ O'zim yozaman"])
        await state.set_state(InviteStates.step_10_text)
        await msg.answer(
            f"10/10. Taklif matnini tanlang:\n\n{preview_list}",
            reply_markup=_nav_kb(btns),
        )

    async def _show_template_previews(msg: types.Message, state: FSMContext, user_id: int, offset: int = 0):
        data = await state.get_data()
        payload = data["payload"]
        templates = invite_engine.discover_templates()
        batch = templates[offset : offset + 4]
        if not batch:
            await msg.answer("Boshqa shablon qolmadi.")
            return

        wait_sec = invite_engine.get_queue_wait_seconds()
        info_txt = f"⏳ Preview tayyorlanmoqda... (Navbatdasiz, ~{wait_sec} soniya)" if wait_sec else "⏳ Sizning ma'lumotlaringiz bilan shablon preview'i tayyorlanmoqda..."
        wait_msg = await msg.answer(info_txt)

        media = []
        kb_rows = []
        ts = int(time.time() * 1000)
        for idx, t in enumerate(batch, start=offset + 1):
            p_out = os.path.join(temp_dir, f"prev_{user_id}_{t['id']}_{ts}.png")
            await invite_engine.render_invitation(
                t["id"], payload, "post", p_out, preview_width=540
            )
            cap = f"{idx}. {t['nom']}" if len(media) == 0 else None
            media.append(InputMediaPhoto(media=FSInputFile(p_out), caption=cap))
            kb_rows.append([InlineKeyboardButton(text=f"{idx}. {t['nom']}", callback_data=f"inv_tpl:{t['id']}")])

        if offset + 4 < len(templates):
            kb_rows.append([InlineKeyboardButton(text="➡️ Yana ko'rsatish", callback_data=f"inv_more:{offset + 4}")])

        try:
            await wait_msg.delete()
        except Exception:
            pass

        if media:
            await msg.answer_media_group(media=media)
        await state.set_state(InviteStates.choosing_template)
        await msg.answer(
            "Shablonni tanlang:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
        )

    async def _send_final_sizes(
        target_msg: types.Message,
        user_id: int,
        template_id: str,
        payload: dict,
        sizes: list[str],
        inv_id: int | None = None,
        increment_edit: bool = False,
    ) -> int:
        ts = int(time.time() * 1000)
        is_new = inv_id is None
        primary_size = sizes[0]

        if is_new:
            inv_id = await db.create_invitation(
                user_id, template_id, json.dumps(payload, ensure_ascii=False), ",".join(sizes)
            )
        else:
            await db.update_invitation(
                inv_id,
                template_id,
                json.dumps(payload, ensure_ascii=False),
                ",".join(sizes),
                increment_edit=increment_edit,
            )

        for idx, sz in enumerate(sizes):
            is_last = idx == len(sizes) - 1
            rm = _result_inline(inv_id) if is_last else None
            if sz == "a5":
                pdf_out = os.path.join(temp_dir, f"inv_{user_id}_{sz}_{ts}.pdf")
                png_out = os.path.join(temp_dir, f"inv_{user_id}_{sz}_{ts}.png")
                await asyncio.wait_for(invite_engine.render_invitation(template_id, payload, "a5", pdf_out), timeout=45.0)
                await asyncio.wait_for(invite_engine.render_invitation(template_id, payload, "a5", png_out), timeout=45.0)
                await target_msg.answer_document(document=FSInputFile(pdf_out, filename="taklifnoma_A5.pdf"), caption="🖨 Chop A5 (PDF, 300 dpi)")
                await target_msg.answer_document(document=FSInputFile(png_out, filename="taklifnoma_A5.png"), caption="🖨 Chop A5 (PNG, siqilmagan)", reply_markup=rm)
            else:
                png_out = os.path.join(temp_dir, f"inv_{user_id}_{sz}_{ts}.png")
                await asyncio.wait_for(invite_engine.render_invitation(template_id, payload, sz, png_out), timeout=45.0)
                await target_msg.answer_photo(photo=FSInputFile(png_out), caption=f"🖼 Ko'rish uchun ({sz})")
                await target_msg.answer_document(document=FSInputFile(png_out, filename=f"taklifnoma_{sz}.png"), caption=f"📁 Asl sifat ({sz}, siqilmagan PNG)", reply_markup=rm)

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
        u = await db.get_user(message.from_user.id)
        if not u or not u.get("phone_number"):
            from main import ensure_phone_verified
            await ensure_phone_verified(message, state)
            return
        if await db.is_global_cap_reached():
            await state.clear()
            await message.answer("Bugungi limit tugadi, ertaga qayting.", reply_markup=main_kb_fn())
            return
        limits = await db.get_daily_limits(message.from_user.id)
        if limits["invite_left"] <= 0:
            await state.clear()
            await message.answer(
                "Bugungi tekin limit tugadi. Ertaga yana ishlaydi. Hoziroq ko'proq olish uchun 👥 Do'stlarni taklif qilish tugmasini bosing.",
                reply_markup=main_kb_fn(),
            )
            return
        await state.clear()
        await _ask_step_1(message, state)

    @dp.message(InviteStates.step_1_event_type, F.text)
    async def handle_step_1(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await state.clear()
            await message.answer("Boshlash uchun pastdagi tugmalardan birini tanlang 👇", reply_markup=main_kb_fn())
            return
        events = invite_engine.load_texts_uz()["events"]
        chosen = next((k for k, v in events.items() if v["label"] == message.text.strip()), None)
        if not chosen:
            await message.answer("Iltimos, tugmalardan birini tanlang.")
            return
        await state.update_data(event_type=chosen, event_title=events[chosen]["title"])
        await _ask_step_2(message, state)

    @dp.message(InviteStates.step_2_names, F.text)
    async def handle_step_2_first(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_1(message, state)
            return
        name = invite_engine.validate_person_name(message.text)
        if not name:
            await message.answer("⚠️ Ism 2–30 belgi, faqat harflar, bo'shliq, tire va apostrofdan iborat bo'lsin.")
            return
        await state.update_data(groom=name, bride="")
        data = await state.get_data()
        if invite_engine.load_texts_uz()["events"][data["event_type"]]["two_names"]:
            await state.set_state(InviteStates.step_2_second_name)
            await message.answer("2/10 (davomi). Kelinning ismini yozing (2–30 belgi):", reply_markup=_nav_kb())
        else:
            await _ask_step_3(message, state)

    @dp.message(InviteStates.step_2_second_name, F.text)
    async def handle_step_2_second(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_2(message, state)
            return
        name = invite_engine.validate_person_name(message.text)
        if not name:
            await message.answer("⚠️ Ism 2–30 belgi, faqat harflar, bo'shliq, tire va apostrofdan iborat bo'lsin.")
            return
        await state.update_data(bride=name)
        await _ask_step_3(message, state)

    @dp.message(InviteStates.step_3_on_behalf, F.text)
    async def handle_step_3(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_2(message, state)
            return
        if message.text == "Ota-onalar nomidan":
            await state.set_state(InviteStates.step_3_parent_names)
            await message.answer(
                "3/10 (ixtiyoriy). Ota-onalarning ismlarini yozing yoki o'tkazib yuboring:",
                reply_markup=_nav_kb([["O'tkazib yuborish"]]),
            )
        elif message.text == "Kelin-kuyov nomidan":
            await state.update_data(parents="")
            await _ask_step_4(message, state)
        else:
            await message.answer("Iltimos, tugmalardan birini tanlang.")

    @dp.message(InviteStates.step_3_parent_names, F.text)
    async def handle_step_3_parents(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_3(message, state)
            return
        parents = "" if message.text == "O'tkazib yuborish" else invite_engine.normalize_uzbek_apostrophes(message.text.strip())
        await state.update_data(parents=parents)
        await _ask_step_4(message, state)

    @dp.message(InviteStates.step_4_date, F.text)
    async def handle_step_4(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_3(message, state)
            return
        parsed = invite_engine.parse_wedding_date(message.text)
        if not parsed:
            await message.answer("⚠️ Sana noto'g'ri yoki o'tib ketgan. Masalan: 15.06.2027 yoki 15 iyun 2027:")
            return
        await state.update_data(date_info=parsed)
        await state.set_state(InviteStates.step_4_date_confirm)
        await message.answer(
            f"{parsed['confirm_text']}. To'g'rimi?",
            reply_markup=_nav_kb([["Ha", "Yo'q"]]),
        )

    @dp.message(InviteStates.step_4_date_confirm, F.text)
    async def handle_step_4_confirm(message: types.Message, state: FSMContext):
        if message.text in ("⬅️ Orqaga", "Yo'q"):
            await _ask_step_4(message, state)
            return
        if message.text == "Ha":
            await _ask_step_5(message, state)
            return
        await message.answer("Iltimos, Ha yoki Yo'q tugmasini bosing.")

    @dp.message(InviteStates.step_5_time, F.text)
    async def handle_step_5(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_4(message, state)
            return
        t_val = invite_engine.parse_time_hhmm(message.text)
        if not t_val:
            await message.answer("⚠️ Vaqtni HH:MM ko'rinishida yozing (masalan: 18:00):")
            return
        await state.update_data(time=t_val)
        await state.set_state(InviteStates.step_5_gathering_time)
        await message.answer(
            "5/10 (ixtiyoriy). Yig'ilish vaqtini yozing (HH:MM) yoki o'tkazib yuboring:",
            reply_markup=_nav_kb([["O'tkazib yuborish"]]),
        )

    @dp.message(InviteStates.step_5_gathering_time, F.text)
    async def handle_step_5_gather(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_5(message, state)
            return
        if message.text == "O'tkazib yuborish":
            await state.update_data(gathering_time="")
        else:
            t_val = invite_engine.parse_time_hhmm(message.text)
            if not t_val:
                await message.answer("⚠️ HH:MM formatida yozing (masalan: 17:30) yoki O'tkazib yuborish ni bosing:")
                return
            await state.update_data(gathering_time=t_val)
        await _ask_step_6(message, state)

    @dp.message(InviteStates.step_6_venue, F.text)
    async def handle_step_6(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_5(message, state)
            return
        await state.update_data(venue=invite_engine.normalize_uzbek_apostrophes(message.text.strip()))
        await _ask_step_7(message, state)

    @dp.message(InviteStates.step_7_address, F.text)
    async def handle_step_7(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_6(message, state)
            return
        await state.update_data(address=invite_engine.normalize_uzbek_apostrophes(message.text.strip()))
        await _ask_step_8(message, state)

    @dp.message(InviteStates.step_8_map_url, F.text)
    async def handle_step_8(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_7(message, state)
            return
        if message.text == "O'tkazib yuborish":
            await state.update_data(map_url="")
        else:
            valid = invite_engine.validate_map_url(message.text)
            if not valid:
                await message.answer("⚠️ Faqat Google Maps yoki Yandex Maps https havolasini yuboring yoki O'tkazib yuborish ni bosing.")
                return
            await state.update_data(map_url=valid)
        await _ask_step_9(message, state)

    @dp.message(InviteStates.step_9_phone, F.text)
    async def handle_step_9(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_8(message, state)
            return
        if message.text == "O'tkazib yuborish":
            await state.update_data(phone="")
        else:
            phones = invite_engine.normalize_uz_phones(message.text)
            if not phones:
                await message.answer("⚠️ O'zbekiston raqamini yozing (+998901234567, ko'pi bilan 2 ta) yoki O'tkazib yuborish ni bosing.")
                return
            await state.update_data(phone=" | ".join(phones))
        await _ask_step_10(message, state)

    @dp.message(InviteStates.step_10_text, F.text)
    async def handle_step_10(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_9(message, state)
            return
        data = await state.get_data()
        ev = invite_engine.load_texts_uz()["events"][data["event_type"]]
        variants = ev["texts"]
        names_str = f"{data['groom']} va {data['bride']}" if data.get("bride") else data["groom"]

        if message.text == "✍️ O'zim yozaman":
            await state.set_state(InviteStates.step_10_custom_text)
            await message.answer("Taklif matnini yozing (ko'pi bilan 220 belgi):", reply_markup=_nav_kb())
            return

        if message.text.startswith("Variant "):
            try:
                idx = int(message.text.replace("Variant ", "").strip()) - 1
                chosen_text = variants[idx].format(names=names_str)
            except Exception:
                await message.answer("Iltimos, variantlardan birini tanlang.")
                return
        else:
            if len(message.text.strip()) > 220:
                await message.answer("⚠️ Matn 220 belgidan oshmasin. Qisqartirib yozing.")
                return
            chosen_text = invite_engine.normalize_uzbek_apostrophes(message.text.strip())

        await _finalize_draft_and_preview(message, state, chosen_text)

    @dp.message(InviteStates.step_10_custom_text, F.text)
    async def handle_step_10_custom(message: types.Message, state: FSMContext):
        if message.text == "⬅️ Orqaga":
            await _ask_step_10(message, state)
            return
        txt = message.text.strip()
        if len(txt) > 220 or len(txt) < 5:
            await message.answer("⚠️ Matn 5 dan 220 belgigacha bo'lishi kerak.")
            return
        await _finalize_draft_and_preview(message, state, invite_engine.normalize_uzbek_apostrophes(txt))

    async def _finalize_draft_and_preview(message: types.Message, state: FSMContext, invite_text: str):
        data = await state.get_data()
        payload = {
            "event_type": data["event_type"],
            "event_title": data["event_title"],
            "groom": data["groom"],
            "bride": data.get("bride", ""),
            "parents": data.get("parents", ""),
            "invite_text": invite_text,
            "date": data["date_info"]["formatted"],
            "date_confirm": data["date_info"]["confirm_text"],
            "time": data["time"],
            "gathering_time": data.get("gathering_time", ""),
            "venue": data["venue"],
            "address": data["address"],
            "map_url": data.get("map_url", ""),
            "phone": data.get("phone", ""),
        }
        await state.update_data(payload=payload)
        await db.save_invite_draft(message.from_user.id, json.dumps(payload, ensure_ascii=False))
        await _show_template_previews(message, state, message.from_user.id, offset=0)

    @dp.message(InviteStates.choosing_template, F.text == "⬅️ Orqaga")
    async def handle_tpl_back(message: types.Message, state: FSMContext):
        await _ask_step_10(message, state)

    @dp.callback_query(F.data.startswith("inv_more:"))
    async def cb_more_templates(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        offset = int(callback.data.split(":")[1])
        await _show_template_previews(callback.message, state, callback.from_user.id, offset=offset)

    @dp.callback_query(F.data.startswith("inv_tpl:"))
    async def cb_pick_template(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        tpl_id = callback.data.split(":")[1]
        data = await state.get_data()

        restyle_inv_id = data.get("restyle_inv_id")
        if restyle_inv_id:
            inv = await db.get_invitation(restyle_inv_id)
            if not inv or inv["user_id"] != callback.from_user.id:
                await state.clear()
                return
            payload = json.loads(inv["payload_json"])
            sizes = inv["size_type"].split(",")
            await state.clear()
            await _send_final_sizes(callback.message, callback.from_user.id, tpl_id, payload, sizes, inv_id=restyle_inv_id, increment_edit=True)
            return

        await state.update_data(template_id=tpl_id, selected_sizes=["post"])
        await state.set_state(InviteStates.choosing_sizes)
        await callback.message.answer(
            "O'lchamlarni tanlang (bir nechtasini belgilash mumkin) va «Tanlanganlarni yuborish» ni bosing:",
            reply_markup=_sizes_kb(["post"]),
        )

    @dp.message(InviteStates.choosing_sizes, F.text == "⬅️ Orqaga")
    async def handle_sizes_back(message: types.Message, state: FSMContext):
        await _show_template_previews(message, state, message.from_user.id, offset=0)

    @dp.callback_query(InviteStates.choosing_sizes, F.data.startswith("inv_sz_tog:"))
    async def cb_toggle_size(callback: types.CallbackQuery, state: FSMContext):
        code = callback.data.split(":")[1]
        data = await state.get_data()
        selected = list(data.get("selected_sizes", ["post"]))
        if code in selected:
            if len(selected) > 1:
                selected.remove(code)
            else:
                await callback.answer("Kamida bitta o'lcham tanlanishi kerak.")
                return
        else:
            selected.append(code)
        await state.update_data(selected_sizes=selected)
        await callback.answer()
        await callback.message.edit_reply_markup(reply_markup=_sizes_kb(selected))

    @dp.callback_query(InviteStates.choosing_sizes, F.data == "inv_sz_send")
    async def cb_send_selected_sizes(callback: types.CallbackQuery, state: FSMContext):
        user_id = callback.from_user.id
        if not heavy_rate_limiter.allow(user_id):
            await callback.answer("⏳ Juda tez so'rov yuboryapsiz. 1 daqiqadan so'ng urinib ko'ring.", show_alert=True)
            return
        await callback.answer()
        data = await state.get_data()
        sizes = data.get("selected_sizes", ["post"])

        resize_inv_id = data.get("resize_inv_id")
        if resize_inv_id:
            inv = await db.get_invitation(resize_inv_id)
            if not inv or inv["user_id"] != user_id:
                await state.clear()
                return
            payload = json.loads(inv["payload_json"])
            await state.clear()
            await _send_final_sizes(callback.message, user_id, inv["template_id"], payload, sizes, inv_id=resize_inv_id, increment_edit=True)
            return

        if await db.is_global_cap_reached():
            await state.clear()
            await callback.message.answer("Bugungi limit tugadi, ertaga qayting.", reply_markup=main_kb_fn())
            return

        limits = await db.get_daily_limits(user_id)
        if limits["invite_left"] <= 0:
            await state.clear()
            await callback.message.answer(
                "Bugungi tekin limit tugadi. Ertaga yana ishlaydi.", reply_markup=main_kb_fn()
            )
            return

        wait_msg = await callback.message.answer("⏳ Taklifnoma tayyorlanmoqda...")
        try:
            await _send_final_sizes(
                callback.message,
                user_id,
                data.get("template_id", "klassik_oltin"),
                data["payload"],
                sizes,
                inv_id=None,
            )
            await state.clear()
        except invite_engine.TextTooLongError as te:
            await callback.message.answer(f"⚠️ {te}")
        except Exception as e:
            logger.error(f"Invite final render error: {type(e).__name__}")
            await callback.message.answer(
                "Kechirasiz, bu safar chiqmadi. Limitingiz yechilmadi, qayta urinib ko'ring.",
                reply_markup=main_kb_fn(),
            )
        finally:
            try:
                await wait_msg.delete()
            except Exception:
                pass

    @dp.callback_query(F.data.startswith("inv_ef:"))
    async def cb_edit_field(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        _, inv_id_s, field = callback.data.split(":")
        inv_id = int(inv_id_s)
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id:
            return
        if inv["edit_count"] >= config.INVITE_MAX_EDITS:
            await callback.message.answer(f"Tahrirlash limiti ({config.INVITE_MAX_EDITS} marta) tugadi.")
            return
        await state.set_state(InviteStates.editing_field)
        await state.update_data(edit_inv_id=inv_id, edit_field=field)
        prompts = {
            "names": "Yangi ism(lar)ni yozing (masalan: O'ktam va Sa'diya):",
            "datetime": "Yangi sana va vaqtni yozing (masalan: 15.06.2027 18:00):",
            "address": "Yangi to'yxona va manzilni yozing (vergul bilan ajrating):",
        }
        await callback.message.answer(prompts.get(field, "Yangi qiymatni yozing:"), reply_markup=_nav_kb())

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
        payload = json.loads(inv["payload_json"])
        val = message.text.strip()

        if field == "names":
            parts = [p.strip() for p in val.split(" va ", 1)]
            g = invite_engine.validate_person_name(parts[0])
            if not g:
                await message.answer("⚠️ Ism noto'g'ri (2–30 belgi).")
                return
            payload["groom"] = g
            if len(parts) > 1:
                b = invite_engine.validate_person_name(parts[1])
                if not b:
                    await message.answer("⚠️ Ikkinchi ism noto'g'ri.")
                    return
                payload["bride"] = b
        elif field == "datetime":
            tokens = val.split()
            if len(tokens) < 2:
                await message.answer("⚠️ Sana va vaqtni yozing (masalan: 15.06.2027 18:00):")
                return
            d_info = invite_engine.parse_wedding_date(" ".join(tokens[:-1]))
            t_info = invite_engine.parse_time_hhmm(tokens[-1])
            if not d_info or not t_info:
                await message.answer("⚠️ Sana yoki vaqt noto'g'ri.")
                return
            payload["date"] = d_info["formatted"]
            payload["date_confirm"] = d_info["confirm_text"]
            payload["time"] = t_info
        elif field == "address":
            if "," in val:
                v_part, a_part = val.split(",", 1)
                payload["venue"] = invite_engine.normalize_uzbek_apostrophes(v_part.strip())
                payload["address"] = invite_engine.normalize_uzbek_apostrophes(a_part.strip())
            else:
                payload["address"] = invite_engine.normalize_uzbek_apostrophes(val)

        await state.clear()
        await _send_final_sizes(
            message,
            message.from_user.id,
            inv["template_id"],
            payload,
            inv["size_type"].split(","),
            inv_id=inv_id,
            increment_edit=True,
        )

    @dp.callback_query(F.data.startswith("inv_restyle:"))
    async def cb_restyle(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        inv_id = int(callback.data.split(":")[1])
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id or inv["edit_count"] >= config.INVITE_MAX_EDITS:
            return
        await state.update_data(restyle_inv_id=inv_id, payload=json.loads(inv["payload_json"]))
        await _show_template_previews(callback.message, state, callback.from_user.id, offset=0)

    @dp.callback_query(F.data.startswith("inv_resize:"))
    async def cb_resize(callback: types.CallbackQuery, state: FSMContext):
        await callback.answer()
        inv_id = int(callback.data.split(":")[1])
        inv = await db.get_invitation(inv_id)
        if not inv or inv["user_id"] != callback.from_user.id or inv["edit_count"] >= config.INVITE_MAX_EDITS:
            return
        sizes = inv["size_type"].split(",")
        await state.set_state(InviteStates.choosing_sizes)
        await state.update_data(resize_inv_id=inv_id, selected_sizes=sizes)
        await callback.message.answer("📐 Yangi o'lchamlarni tanlang:", reply_markup=_sizes_kb(sizes))
