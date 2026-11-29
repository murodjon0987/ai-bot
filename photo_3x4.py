import asyncio
import logging
import math
import os
import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF_ENABLED = True
except ImportError:
    HEIF_ENABLED = False

logger = logging.getLogger(__name__)

_REMBG_SESSION = None
_YUNET_PATH = os.path.join(os.path.dirname(__file__), "assets", "face_detection_yunet_2023mar.onnx")

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "HEIC"}


class PhotoValidationError(Exception):
    """Foydalanuvchi rasmi 3x4 talablariga javob bermaganda aniq sabab qaytaradi."""


def _get_rembg_session():
    global _REMBG_SESSION
    if _REMBG_SESSION is None:
        from rembg import new_session
        _REMBG_SESSION = new_session("u2netp")
    return _REMBG_SESSION


def _detect_faces_yunet(bgr_img: np.ndarray, score_threshold: float = 0.72):
    if not os.path.exists(_YUNET_PATH):
        raise RuntimeError("Face detection modeli topilmadi: assets/face_detection_yunet_2023mar.onnx")
    h, w = bgr_img.shape[:2]
    detector = cv2.FaceDetectorYN.create(_YUNET_PATH, "", (w, h), score_threshold, 0.3, 5000)
    _, faces = detector.detect(bgr_img)
    if faces is None:
        return []
    return faces


def _validate_and_process_sync(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
) -> dict:
    # 1. Format va fayl ochilishini tekshirish
    try:
        with Image.open(input_path) as raw_img:
            fmt = (raw_img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise PhotoValidationError(
                    "Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring."
                )
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
    except PhotoValidationError:
        raise
    except Exception:
        raise PhotoValidationError("Rasmni o'qib bo'lmadi. Iltimos, boshqa rasm yuboring.")

    # Katta rasmlarni RAM uchun optimallashtirish
    w, h = img.size
    if max(w, h) > 2200:
        scale = 2200 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        w, h = img.size

    if min(w, h) < 200:
        raise PhotoValidationError("Rasm o'lchami juda kichik. Sifatliroq rasm yuboring.")

    # 2. Yuz aniqlash va sifat tekshiruvlari (OpenCV YuNet)
    cv_rgb = np.array(img)
    cv_bgr = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2GRAY)

    faces = _detect_faces_yunet(cv_bgr)

    if len(faces) == 0:
        raise PhotoValidationError(
            "Yuz topilmadi. Iltimos, yuzingiz aniq ko'rinadigan, to'g'ri qaragan rasm yuboring."
        )
    if len(faces) > 1:
        raise PhotoValidationError(
            f"Rasmda {len(faces)} ta odam bor. 3x4 hujjat foto uchun faqat 1 kishi bo'lishi kerak."
        )

    face = faces[0]
    fx, fy, fw, fh = [int(v) for v in face[:4]]
    fx = max(0, fx)
    fy = max(0, fy)
    fw = min(fw, w - fx)
    fh = min(fh, h - fy)

    if fw < max(60, int(w * 0.11)):
        raise PhotoValidationError(
            "Yuz juda kichik yoki uzoqdan olingan. Yaqinroq tushilgan rasm yuboring."
        )

    face_gray = gray[fy : fy + fh, fx : fx + fw]

    # Qorong'ulik tekshiruvi
    if float(np.mean(face_gray)) < 45.0 or float(np.mean(gray)) < 40.0:
        raise PhotoValidationError(
            "Rasm juda qorong'u. Yorug'roq joyda olingan rasm yuboring."
        )

    # Loyqalik tekshiruvi (Laplacian variance)
    blur_score = float(cv2.Laplacian(face_gray, cv2.CV_64F).var())
    if blur_score < 28.0:
        raise PhotoValidationError("Rasm loyqa. Tiniqroq rasm yuboring.")

    # Bosh qiyshiqligi tekshiruvi (YuNet ko'z koordinatalari bo'yicha)
    rx, ry_eye = float(face[4]), float(face[5])
    lx, ly_eye = float(face[6]), float(face[7])
    if abs(lx - rx) > fw * 0.15:
        angle = abs(math.degrees(math.atan2(ly_eye - ry_eye, lx - rx)))
        if angle > 13.0:
            raise PhotoValidationError(
                "Bosh qiyshiq turibdi. To'g'ri qarab tushilgan rasm yuboring."
            )

    # 3. Lokal fon olib tashlash (rembg) va oq fon
    from rembg import remove
    session = _get_rembg_session()
    cutout = remove(img, session=session).convert("RGBA")
    white_bg = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    white_bg.paste(cutout, (0, 0), cutout)
    clean_rgb = white_bg.convert("RGB")

    # 4. Yuz koordinatasiga qarab 3x4 kesish (354 x 472 px @ 300 dpi)
    face_cx = fx + fw / 2.0
    face_cy = fy + fh / 2.0

    # Hujjat talabiga mos proporsiya: yuz balandligi kadr balandligining ~45%
    crop_h = int(fh / 0.45)
    crop_w = int(crop_h * (354.0 / 472.0))

    # Agar rasm kichikroq bo'lsa chegaralarga moslash
    if crop_w > w or crop_h > h:
        scale_lim = min(w / crop_w, h / crop_h)
        crop_w = int(crop_w * scale_lim)
        crop_h = int(crop_h * scale_lim)

    left = int(round(face_cx - crop_w / 2.0))
    top = int(round(fy - crop_h * 0.16))  # Bosh tepasidan ~16% joy qoldirish

    left = max(0, min(left, w - crop_w))
    top = max(0, min(top, h - crop_h))

    cropped = clean_rgb.crop((left, top, left + crop_w, top + crop_h))
    single = cropped.resize((354, 472), Image.Resampling.LANCZOS)
    single.save(single_png_path, "PNG", dpi=(300, 300))

    # 5. 6 talik 10x15 sm varaq (1181 x 1772 px @ 300 dpi): 2 ustun x 3 qator
    sheet_w, sheet_h = 1181, 1772
    sheet = Image.new("RGB", (sheet_w, sheet_h), (255, 255, 255))

    # Yupqa kesish ramkasi (354x472 -> tashqi chegarasi ko'rinishi uchun)
    tile = ImageOps.expand(single, border=2, fill="#cbd5e1").resize((354, 472), Image.Resampling.LANCZOS)
    cols_x = [157, 670]
    rows_y = [92, 650, 1208]
    for ry in rows_y:
        for cx in cols_x:
            sheet.paste(tile, (cx, ry))

    sheet.save(sheet_png_path, "PNG", dpi=(300, 300))
    sheet.save(sheet_pdf_path, "PDF", resolution=300.0)

    return {
        "single_size": single.size,
        "sheet_size": sheet.size,
        "blur_score": round(blur_score, 1),
    }


async def process_3x4_photo(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _validate_and_process_sync,
        input_path,
        single_png_path,
        sheet_png_path,
        sheet_pdf_path,
    )
