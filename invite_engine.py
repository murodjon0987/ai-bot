import asyncio
import json
import math
import os
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse
import qrcode
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
TEXTS_PATH = os.path.join(BASE_DIR, "assets", "texts_uz.json")
TASHKENT_TZ = timezone(timedelta(hours=5))

# Bir vaqtda ko'pi bilan 2 ta render (512 MB RAM himoyasi)
render_semaphore = asyncio.Semaphore(2)
_queued_renders = 0

SIZE_SPECS = {
    "story": (1080, 1920),
    "post": (1080, 1350),
    "square": (1080, 1080),
    "a5": (1748, 2480),
}

UZ_MONTHS = {
    1: "yanvar", 2: "fevral", 3: "mart", 4: "aprel",
    5: "may", 6: "iyun", 7: "iyul", 8: "avgust",
    9: "sentabr", 10: "oktabr", 11: "noyabr", 12: "dekabr",
}
UZ_MONTH_LOOKUP = {v: k for k, v in UZ_MONTHS.items()}
UZ_MONTH_LOOKUP.update({"sentyabr": 9, "oktyabr": 10})

UZ_WEEKDAYS = {
    0: "dushanba", 1: "seshanba", 2: "chorshanba", 3: "payshanba",
    4: "juma", 5: "shanba", 6: "yakshanba",
}

ALLOWED_MAP_DOMAINS = (
    "maps.google.",
    "google.com",
    "www.google.com",
    "goo.gl",
    "maps.app.goo.gl",
    "yandex.",
)


class TextTooLongError(Exception):
    """Matn max_lines va min_font chegarasida ham sig'maganda."""


def load_texts_uz() -> dict:
    with open(TEXTS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def discover_templates() -> list[dict]:
    items = []
    if not os.path.exists(TEMPLATES_DIR):
        return items
    for name in os.listdir(TEMPLATES_DIR):
        mpath = os.path.join(TEMPLATES_DIR, name, "manifest.json")
        if os.path.isfile(mpath):
            with open(mpath, "r", encoding="utf-8") as f:
                items.append(json.load(f))
    items.sort(key=lambda t: t.get("order", 999))
    return items


def get_template(template_id: str) -> dict | None:
    mpath = os.path.join(TEMPLATES_DIR, template_id, "manifest.json")
    if os.path.isfile(mpath):
        with open(mpath, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def normalize_uzbek_apostrophes(text: str) -> str:
    """Foydalanuvchi kiritgan ' ` ‘ ʼ belgilarni yagona to'g'ri OFL gliflariga normallashtiradi."""
    if not text:
        return ""
    # o' / g' / O' / G' -> o‘ / g‘ (U+2018)
    text = re.sub(r"([oOgG])[\'`‘ʼ’ʻ]", lambda m: f"{m.group(1)}\u2018", text)
    # Qolgan ' ` ʼ -> ’ (U+2019)
    text = re.sub(r"[\'`ʼ]", "\u2019", text)
    return text


def validate_person_name(raw: str) -> str | None:
    cleaned = " ".join(raw.strip().split())
    if not (2 <= len(cleaned) <= 30):
        return None
    if not re.match(r"^[A-Za-zА-Яа-яЎҚҒҲўқғҳЁё\s\-\'‘’ʻ`ʼ]+$", cleaned):
        return None
    return normalize_uzbek_apostrophes(cleaned)


def parse_wedding_date(raw: str) -> dict | None:
    cleaned = " ".join(raw.strip().lower().split())
    day = month = year = None

    m1 = re.match(r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{4})$", cleaned)
    if m1:
        day, month, year = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
    else:
        m2 = re.match(r"^(\d{1,2})[\-\s]+([a-z]+)[,\s]+(\d{4})(?:-?yil)?$", cleaned)
        if m2 and m2.group(2) in UZ_MONTH_LOOKUP:
            day = int(m2.group(1))
            month = UZ_MONTH_LOOKUP[m2.group(2)]
            year = int(m2.group(3))

    if not (day and month and year):
        return None
    try:
        dt = datetime(year, month, day)
    except ValueError:
        return None

    today = datetime.now(TASHKENT_TZ).date()
    if dt.date() < today or year > 2040:
        return None

    weekday = UZ_WEEKDAYS[dt.weekday()]
    formatted = f"{day}-{UZ_MONTHS[month]}, {year}-yil"
    return {
        "formatted": formatted,
        "weekday": weekday,
        "confirm_text": f"{formatted}, {weekday}",
    }


def parse_time_hhmm(raw: str) -> str | None:
    cleaned = raw.strip().replace(".", ":")
    m = re.match(r"^(\d{1,2}):(\d{2})$", cleaned)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return f"{hh:02d}:{mm:02d}"


def validate_map_url(raw: str) -> str | None:
    url = raw.strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        return None
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().split(":")[0]
    path = (parsed.path or "").lower()
    if host.startswith("maps.google.") or host == "maps.app.goo.gl":
        return url
    if host in ("google.com", "www.google.com", "goo.gl") and "/maps" in path:
        return url
    if "yandex." in host and "/maps" in path:
        return url
    return None


def normalize_uz_phones(raw: str) -> list[str] | None:
    parts = [p.strip() for p in re.split(r"[,;\n]+", raw.strip()) if p.strip()]
    if not parts or len(parts) > 2:
        return None
    res = []
    for p in parts:
        digits = re.sub(r"\D", "", p)
        if len(digits) == 9:
            digits = "998" + digits
        if len(digits) == 12 and digits.startswith("998"):
            res.append(f"+{digits[:3]} {digits[3:5]} {digits[5:8]}-{digits[8:10]}-{digits[10:12]}")
        else:
            return None
    return res


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    hx = hx.lstrip("#")
    return tuple(int(hx[i : i + 2], 16) for i in (0, 2, 4))


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    def _lum(hx):
        vals = []
        for c in _hex_to_rgb(hx):
            s = c / 255.0
            vals.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

    l1, l2 = _lum(fg_hex), _lum(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _draw_ornament_klassik_oltin(canvas: Image.Image, colors: dict):
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m1 = int(min(W, H) * 0.038)
    m2 = int(min(W, H) * 0.052)
    bw1 = max(3, int(min(W, H) * 0.004))
    bw2 = max(2, int(min(W, H) * 0.002))
    d.rectangle([(m1, m1), (W - m1, H - m1)], outline=colors["frame_outer"], width=bw1)
    d.rectangle([(m2, m2), (W - m2, H - m2)], outline=colors["frame_inner"], width=bw2)

    cs = int(min(W, H) * 0.065)
    m3 = int(min(W, H) * 0.066)
    for x, y, dx, dy in [(m3, m3, 1, 1), (W - m3, m3, -1, 1), (m3, H - m3, 1, -1), (W - m3, H - m3, -1, -1)]:
        d.line([(x, y), (x + dx * cs, y)], fill=colors["ornament"], width=bw1)
        d.line([(x, y), (x, y + dy * cs)], fill=colors["ornament"], width=bw1)
        r = max(4, bw1 + 2)
        d.ellipse([(x + dx * 16 - r, y + dy * 16 - r), (x + dx * 16 + r, y + dy * 16 + r)], fill=colors["ornament"])


ORNAMENT_DRAWERS = {
    "klassik_oltin": _draw_ornament_klassik_oltin,
}


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            test_line = f"{current} {word}"
            b = draw.textbbox((0, 0), test_line, font=font)
            if (b[2] - b[0]) <= max_width:
                current = test_line
            else:
                lines.append(current)
                current = word
        bc = draw.textbbox((0, 0), current, font=font)
        if (bc[2] - bc[0]) > max_width:
            chunk = ""
            for ch in current:
                tc = chunk + ch
                b = draw.textbbox((0, 0), tc, font=font)
                if (b[2] - b[0]) <= max_width:
                    chunk = tc
                else:
                    if chunk:
                        lines.append(chunk)
                    chunk = ch
            if chunk:
                lines.append(chunk)
        else:
            lines.append(current)
    return lines


def _draw_slot_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path: str,
    W: int,
    H: int,
    slot: dict,
    fill: str,
    center_x: int | None = None,
    line_spacing: float = 1.25,
) -> None:
    text = normalize_uzbek_apostrophes(text.strip())
    if not text:
        return

    max_w = int(W * slot["w"])
    max_h = int(H * slot["h"])
    top_y = int(H * slot["y"])
    cx = center_x if center_x is not None else W // 2
    max_lines = slot.get("max_lines", 4)
    min_f = slot.get("min_font", 16)
    max_f = slot.get("max_font", 36)

    chosen = None
    for sz in range(max_f, min_f - 1, -2):
        font = ImageFont.truetype(font_path, sz)
        lines = _wrap_text(draw, text, font, max_w)
        if len(lines) > max_lines:
            continue
        sb = draw.textbbox((0, 0), "Ag‘Ўқ", font=font)
        lh = int((sb[3] - sb[1]) * line_spacing) + 4
        total_h = lh * len(lines)
        max_lw = max((draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0]) for ln in lines)
        if total_h <= max_h and max_lw <= max_w:
            chosen = (font, lines, lh)
            break

    if chosen is None:
        raise TextTooLongError("Matn juda uzun, qisqartiring.")

    font, lines, lh = chosen
    y = top_y
    for ln in lines:
        if ln:
            b = draw.textbbox((0, 0), ln, font=font)
            lw = b[2] - b[0]
            draw.text((cx - lw // 2, y), ln, fill=fill, font=font)
        y += lh


def _render_sync(
    template_id: str,
    payload: dict,
    size_type: str,
    output_path: str,
    preview_width: int | None = None,
    hide_watermark: bool = False,
) -> str:
    tpl = get_template(template_id)
    if not tpl:
        raise ValueError(f"Shablon topilmadi: {template_id}")

    W, H = SIZE_SPECS[size_type]
    colors = tpl["colors"]
    canvas = Image.new("RGB", (W, H), colors["bg"])

    orn_fn = ORNAMENT_DRAWERS.get(tpl.get("ornament_style", ""), _draw_ornament_klassik_oltin)
    orn_fn(canvas, colors)

    draw = ImageDraw.Draw(canvas)
    title_font = os.path.join(BASE_DIR, tpl["fonts"]["title"])
    body_font = os.path.join(BASE_DIR, tpl["fonts"]["body"])
    slots = tpl["slots"][size_type]

    # 1. Sarlavha
    _draw_slot_text(draw, payload.get("event_title", "NIKOH TO'YI TAKLIFNOMASI"), body_font, W, H, slots["title"], colors["title"])

    # 2. Ota-onalar (ixtiyoriy)
    parents = payload.get("parents", "").strip()
    if parents:
        _draw_slot_text(draw, parents, body_font, W, H, slots["parents"], colors["muted"])

    # 3. Ism(lar)
    if payload.get("bride"):
        names_text = f"{payload['groom']}\nva\n{payload['bride']}"
    else:
        names_text = payload.get("groom", "")
    _draw_slot_text(draw, names_text, title_font, W, H, slots["names"], colors["names"], line_spacing=1.12)

    # 4. Taklif matni
    _draw_slot_text(draw, payload.get("invite_text", ""), body_font, W, H, slots["invite_text"], colors["body"], line_spacing=1.28)

    # 5. Sana va hafta kuni
    date_line = payload.get("date_confirm", payload.get("date", ""))
    _draw_slot_text(draw, date_line, body_font, W, H, slots["date_block"], colors["title"])

    # 6. Vaqt
    t_str = f"Soat {payload.get('time', '')}"
    if payload.get("gathering_time"):
        t_str += f" (Yig‘ilish: {payload['gathering_time']})"
    _draw_slot_text(draw, t_str, body_font, W, H, slots["time_block"], colors["body"])

    # 7. To'yxona & Manzil
    _draw_slot_text(draw, payload.get("venue", ""), title_font, W, H, slots["venue"], colors["names"])
    _draw_slot_text(draw, payload.get("address", ""), body_font, W, H, slots["address"], colors["body"])

    # 8. Telefon + QR
    phone_cx = int(W * 0.37) if payload.get("map_url") else W // 2
    if payload.get("phone"):
        _draw_slot_text(draw, f"Tel: {payload['phone']}", body_font, W, H, slots["phone"], colors["muted"], center_x=phone_cx)

    if payload.get("map_url"):
        qr_slot = slots["qr"]
        qr_sz = max(140, int(W * qr_slot["size"]))
        qr = qrcode.QRCode(border=1, box_size=10, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(payload["map_url"])
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color=colors["qr_fg"], back_color=colors["qr_bg"]).convert("RGB")
        qr_img = qr_img.resize((qr_sz, qr_sz), Image.Resampling.NEAREST)
        canvas.paste(qr_img, (int(W * qr_slot["x"]), int(H * qr_slot["y"])))

    # 9. Kichik pastki yozuv
    if not hide_watermark:
        wm_font = ImageFont.truetype(body_font, max(16, int(W * 0.017)))
        wm_text = "Tekin Foto Studiya"
        wb = draw.textbbox((0, 0), wm_text, font=wm_font)
        draw.text(((W - (wb[2] - wb[0])) // 2, int(H * 0.92)), wm_text, fill=colors["muted"], font=wm_font)

    if preview_width:
        ph = int(H * (preview_width / W))
        canvas = canvas.resize((preview_width, ph), Image.Resampling.LANCZOS)

    if output_path.lower().endswith(".pdf"):
        canvas.save(output_path, "PDF", resolution=300.0)
    else:
        canvas.save(output_path, "PNG", optimize=True, dpi=(300, 300))
    return output_path


async def render_invitation(
    template_id: str,
    payload: dict,
    size_type: str,
    output_path: str,
    preview_width: int | None = None,
    hide_watermark: bool = False,
) -> str:
    global _queued_renders
    _queued_renders += 1
    try:
        async with render_semaphore:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                None,
                _render_sync,
                template_id,
                payload,
                size_type,
                output_path,
                preview_width,
                hide_watermark,
            )
    finally:
        _queued_renders = max(0, _queued_renders - 1)


def get_queue_wait_seconds() -> int:
    return max(2, _queued_renders * 2) if render_semaphore.locked() else 0
