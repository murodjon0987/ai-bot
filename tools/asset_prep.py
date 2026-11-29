"""
Bir martalik kiyim assetlarini tayyorlash va tekshirish asbobi.
Foydalanish:
    python tools/asset_prep.py --input assets/suits/raw/navy_tie.png --id navy_tie --gender men --name "To'q ko'k kostyum (galstukli)"
Yoki papkadagi barcha fayllar uchun manifest bilan:
    python tools/asset_prep.py --check assets/suit_clean_collar.png
"""
import argparse
import json
import os
import sys
import numpy as np
from PIL import Image, ImageDraw

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITS_DIR = os.path.join(BASE_DIR, "assets", "suits")
PREVIEWS_DIR = os.path.join(SUITS_DIR, "previews")
MANIFEST_PATH = os.path.join(SUITS_DIR, "manifest.json")


def make_checkerboard_preview(rgba_img: Image.Image, out_path: str, cell: int = 16) -> str:
    w, h = rgba_img.size
    bg = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(bg)
    for y in range(0, h, cell):
        for x in range(0, w, cell):
            if ((x // cell) + (y // cell)) % 2 == 0:
                d.rectangle([(x, y), (x + cell, y + cell)], fill=(210, 214, 220))
    bg.paste(rgba_img, (0, 0), rgba_img)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    bg.save(out_path, "PNG")
    return out_path


def validate_suit_asset(rgba_img: Image.Image) -> dict:
    """Kiyim assetini tekshiradi: o'lcham, shaffof yoqa teshigi, chap-o'ng simmetriya."""
    w, h = rgba_img.size
    if w < 300 or h < 180:
        raise ValueError(f"Asset o'lchami juda kichik: {w}x{h} (kamida 300x180 bo'lishi kerak)")

    alpha = np.array(rgba_img.split()[3])
    # Yuqori markazda shaffof bo'yin/yoqa teshigi borligini tekshirish
    neck_zone = alpha[0 : int(h * 0.35), int(w * 0.35) : int(w * 0.65)]
    transparent_ratio = float(np.mean(neck_zone < 30))
    if transparent_ratio < 0.10:
        raise ValueError("Yoqa teshigi shaffof emas (bo'yin o'rni aniqlanmadi)")

    # Chap va o'ng yelka simmetriyasi (alpha mask bo'yicha)
    bin_mask = (alpha > 128).astype(np.float32)
    left_half = bin_mask[:, : w // 2]
    right_half = np.fliplr(bin_mask[:, w - (w // 2) :])
    symmetry = 1.0 - float(np.mean(np.abs(left_half - right_half)))
    if symmetry < 0.72:
        raise ValueError(f"Kiyim nosimmetrik (simmetriya={symmetry:.2f} < 0.72)")

    # Bo'yin markazi va yelka kengligini topish
    ys, xs = np.where(alpha > 128)
    shoulder_w_ratio = float((xs.max() - xs.min()) / w) if len(xs) else 0.9

    return {
        "size": [w, h],
        "neck_transparent_ratio": round(transparent_ratio, 3),
        "symmetry": round(symmetry, 3),
        "shoulder_width_ratio": round(shoulder_w_ratio, 3),
        "neck_center_xy": [0.5, 0.14],
    }


def prepare_suit_asset(
    raw_path: str,
    suit_id: str,
    gender: str,
    name: str,
    neck_hole_polygon: list | None = None,
) -> dict:
    from rembg import remove, new_session
    os.makedirs(SUITS_DIR, exist_ok=True)
    os.makedirs(PREVIEWS_DIR, exist_ok=True)

    with Image.open(raw_path) as raw:
        rgba = raw.convert("RGBA")
        # Agar fon allaqachon shaffof bo'lmasa rembg bilan tozalash
        alpha_arr = np.array(rgba.split()[3])
        if np.min(alpha_arr) > 240:
            rgba = remove(rgba, session=new_session("u2netp")).convert("RGBA")

    # Ixtiyoriy neck_hole_polygon ni shaffof qilish
    if neck_hole_polygon:
        mask = Image.new("L", rgba.size, 255)
        md = ImageDraw.Draw(mask)
        md.polygon([tuple(p) for p in neck_hole_polygon], fill=0)
        cur_a = rgba.split()[3]
        combined_a = Image.composite(cur_a, Image.new("L", rgba.size, 0), mask)
        rgba.putalpha(combined_a)

    meta = validate_suit_asset(rgba)
    out_rgba = os.path.join(SUITS_DIR, f"{suit_id}.png")
    rgba.save(out_rgba, "PNG")

    preview_path = os.path.join(PREVIEWS_DIR, f"{suit_id}_checker.png")
    make_checkerboard_preview(rgba, preview_path)

    return {
        "id": suit_id,
        "gender": gender,
        "name": name,
        "path": f"assets/suits/{suit_id}.png",
        "preview": f"assets/suits/previews/{suit_id}_checker.png",
        **meta,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--id", default="suit_test")
    parser.add_argument("--gender", default="men")
    parser.add_argument("--name", default="Klassik kostyum")
    args = parser.parse_args()

    res = prepare_suit_asset(args.input, args.id, args.gender, args.name)
    print(json.dumps(res, ensure_ascii=False, indent=2))
