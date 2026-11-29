import asyncio
import json
import os
import re
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MANIFEST_PATH = os.path.join(BASE_DIR, "assets", "templates", "manifest.json")

UZ_MONTHS = {
    1: "yanvar",
    2: "fevral",
    3: "mart",
    4: "aprel",
    5: "may",
    6: "iyun",
    7: "iyul",
    8: "avgust",
    9: "sentabr",
    10: "oktabr",
    11: "noyabr",
    12: "dekabr",
}

SIZE_SPECS = {
    "story": (1080, 1920),   # 9:16
    "post": (1080, 1350),    # 4:5
    "pdf": (1748, 2480),     # A5 @ 300 dpi
}


def load_manifest() -> dict:
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_categories() -> list[dict]:
    return load_manifest().get("categories", [])


def get_templates_by_category(cat_id: str) -> list[dict]:
    return [t for t in load_manifest().get("templates", []) if t.get("kategoriya") == cat_id][:4]


def get_template(template_id: str) -> dict | None:
    for t in load_manifest().get("templates", []):
        if t.get("id") == template_id:
            return t
    return None


def parse_and_format_wedding_date(raw: str) -> str | None:
    cleaned = raw.strip()
    m = re.match(r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{4})$", cleaned)
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (2024 <= year <= 2040):
        return None
    try:
        datetime(year, month, day)
    except ValueError:
        return None
    return f"{day}-{UZ_MONTHS[month]}, {year}-yil"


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
            bbox = draw.textbbox((0, 0), test_line, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = test_line
            else:
                lines.append(current)
                current = word
        # Agar bitta so'z ham max_width dan katta bo'lsa, bo'lib yozish
        bbox_c = draw.textbbox((0, 0), current, font=font)
        if (bbox_c[2] - bbox_c[0]) > max_width:
            chunk = ""
            for ch in current:
                t_chunk = chunk + ch
                b = draw.textbbox((0, 0), t_chunk, font=font)
                if (b[2] - b[0]) <= max_width:
                    chunk = t_chunk
                else:
                    if chunk:
                        lines.append(chunk)
                    chunk = ch
            if chunk:
                lines.append(chunk)
        else:
            lines.append(current)
    return lines


def _draw_fitted_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path: str,
    center_x: int,
    top_y: int,
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int,
    fill: str,
    line_spacing: float = 1.28,
) -> int:
    """Matnni berilgan qutiga sig'dirib (avtomatik kichraytirib + qatorga bo'lib) chizadi."""
    if not text.strip():
        return top_y

    chosen_font = None
    chosen_lines = []
    line_h = start_size

    for sz in range(start_size, min_size - 1, -2):
        font = ImageFont.truetype(font_path, sz)
        lines = _wrap_text(draw, text, font, max_width)
        bbox_sample = draw.textbbox((0, 0), "AgʻЎқ", font=font)
        lh = int((bbox_sample[3] - bbox_sample[1]) * line_spacing) + 4
        total_h = lh * len(lines)
        max_lw = max((draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0]) for ln in lines)
        if total_h <= max_height and max_lw <= max_width:
            chosen_font = font
            chosen_lines = lines
            line_h = lh
            break

    if chosen_font is None:
        chosen_font = ImageFont.truetype(font_path, min_size)
        chosen_lines = _wrap_text(draw, text, chosen_font, max_width)
        bbox_sample = draw.textbbox((0, 0), "AgʻЎқ", font=chosen_font)
        line_h = int((bbox_sample[3] - bbox_sample[1]) * line_spacing) + 4

    y = top_y
    for ln in chosen_lines:
        if ln:
            bbox = draw.textbbox((0, 0), ln, font=chosen_font)
            lw = bbox[2] - bbox[0]
            draw.text((center_x - lw // 2, y), ln, fill=fill, font=chosen_font)
        y += line_h
    return y


def _render_sync(template_id: str, payload: dict, size_type: str, output_path: str, hide_watermark: bool = False) -> str:
    tpl = get_template(template_id)
    if not tpl:
        raise ValueError(f"Shablon topilmadi: {template_id}")

    W, H = SIZE_SPECS.get(size_type, SIZE_SPECS["post"])
    bg_abs = os.path.join(BASE_DIR, tpl["bg_path"])

    with Image.open(bg_abs) as bg_src:
        canvas = bg_src.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)

    draw = ImageDraw.Draw(canvas)
    title_font = os.path.join(BASE_DIR, tpl["fonts"]["title"])
    body_font = os.path.join(BASE_DIR, tpl["fonts"]["body"])
    colors = tpl["colors"]
    layout = tpl["layout"]

    max_w = int(W * layout.get("max_width_ratio", 0.74))
    cx = W // 2
    scale = W / 1080.0

    # 1. Sarlavha
    _draw_fitted_text(
        draw,
        "NIKOH TO'YI TAKLIFNOMASI",
        body_font,
        cx,
        int(H * layout["header_y"]),
        max_w,
        int(H * 0.06),
        int(30 * scale),
        int(18 * scale),
        colors["accent"],
    )

    # 2. Kelin-Kuyov ismlari
    groom = payload.get("groom", "").strip()
    bride = payload.get("bride", "").strip()
    names_text = f"{groom}\nva\n{bride}"
    _draw_fitted_text(
        draw,
        names_text,
        title_font,
        cx,
        int(H * layout["names_y"]),
        max_w,
        int(H * 0.16),
        int(66 * scale),
        int(28 * scale),
        colors["names"],
        line_spacing=1.15,
    )

    # 3. Taklif matni
    invite_text = payload.get("invite_text", "").strip()
    _draw_fitted_text(
        draw,
        invite_text,
        body_font,
        cx,
        int(H * layout["text_y"]),
        max_w,
        int(H * 0.21),
        int(34 * scale),
        int(18 * scale),
        colors["body"],
        line_spacing=1.35,
    )

    # 4. Sana, vaqt, manzil
    date_str = payload.get("date", "").strip()
    time_str = payload.get("time", "").strip()
    address_str = payload.get("address", "").strip()
    details_text = f"Sana: {date_str}\nVaqt: soat {time_str}\nManzil: {address_str}"
    _draw_fitted_text(
        draw,
        details_text,
        body_font,
        cx,
        int(H * layout["details_y"]),
        max_w,
        int(H * 0.18),
        int(32 * scale),
        int(17 * scale),
        colors["body"],
        line_spacing=1.4,
    )

    # 5. Ixtiyoriy telefon
    phone = payload.get("phone", "").strip()
    if phone:
        _draw_fitted_text(
            draw,
            f"Ma'lumot uchun: {phone}",
            body_font,
            cx,
            int(H * layout["phone_y"]),
            max_w,
            int(H * 0.05),
            int(26 * scale),
            int(16 * scale),
            colors["muted"],
        )

    # 6. Kichik pastki yozuv ("Tekin Foto Studiya")
    if not hide_watermark:
        wm_font = ImageFont.truetype(body_font, max(16, int(19 * scale)))
        wm_text = "Tekin Foto Studiya"
        wb = draw.textbbox((0, 0), wm_text, font=wm_font)
        ww = wb[2] - wb[0]
        draw.text((cx - ww // 2, int(H * 0.925)), wm_text, fill=colors["muted"], font=wm_font)

    if size_type == "pdf":
        canvas.save(output_path, "PDF", resolution=300.0)
    else:
        canvas.save(output_path, "PNG", optimize=True)
    return output_path


async def render_invitation(
    template_id: str,
    payload: dict,
    size_type: str,
    output_path: str,
    hide_watermark: bool = False,
) -> str:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _render_sync,
        template_id,
        payload,
        size_type,
        output_path,
        hide_watermark,
    )
