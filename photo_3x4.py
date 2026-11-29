import asyncio
import logging
import math
import os
import cv2
import numpy as np
from PIL import Image, ImageOps

import config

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

BG_COLORS = {
    "white": ("Oq", (255, 255, 255)),
    "gray": ("Och kulrang", (229, 231, 235)),
    "blue": ("Och ko'k", (219, 234, 254)),
}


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


def _compute_3x4_crop_box(fx: int, fy: int, fw: int, fh: int, w: int, h: int) -> tuple[int, int, int, int]:
    """HEAD_RATIO asosida 3x4 kesish koordinatasini hisoblaydi."""
    # YuNet yuz qutisi (qosh-iyak) to'liq bosh balandligining ~72% ni tashkil qiladi
    est_head_h = fh / 0.72
    crop_h = int(round(est_head_h / config.HEAD_RATIO))
    crop_w = int(round(crop_h * (354.0 / 472.0)))

    if crop_w > w or crop_h > h:
        scale_lim = min(w / crop_w, h / crop_h)
        crop_w = int(crop_w * scale_lim)
        crop_h = int(crop_h * scale_lim)

    face_cx = fx + fw / 2.0
    left = int(round(face_cx - crop_w / 2.0))
    top = int(round(fy - crop_h * 0.17))

    left = max(0, min(left, w - crop_w))
    top = max(0, min(top, h - crop_h))
    return left, top, crop_w, crop_h


def _validate_and_process_sync(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
    bg_key: str = "white",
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

    faces = _detect_faces_yunet(cv_bgr, score_threshold=0.72)

    if len(faces) == 0:
        raise PhotoValidationError(
            "Yuz topilmadi. Iltimos, yuzingiz aniq ko'rinadigan, to'g'ri qaragan rasm yuboring."
        )
    if len(faces) > 1:
        raise PhotoValidationError(
            f"Rasmda {len(faces)} ta odam bor. 3x4 hujjat foto uchun faqat 1 kishi bo'lishi kerak."
        )

    face = faces[0]
    score = float(face[-1])
    if score < 0.78:
        raise PhotoValidationError(
            "Yuz qisman yopilgan yoki noaniq. To'liq ochiq yuzli rasm yuboring."
        )

    fx, fy, fw, fh = [int(v) for v in face[:4]]
    fx = max(0, fx)
    fy = max(0, fy)
    fw = min(fw, w - fx)
    fh = min(fh, h - fy)

    rx, ry_eye = float(face[4]), float(face[5])
    lx, ly_eye = float(face[6]), float(face[7])
    nx = float(face[8])

    eye_y = (ry_eye + ly_eye) / 2.0
    chin_y = fy + fh
    eye_chin_px = chin_y - eye_y
    if eye_chin_px < config.MIN_EYE_CHIN_PX:
        raise PhotoValidationError(
            "Yuz juda kichik yoki uzoqdan olingan. Yaqinroq tushilgan rasm yuboring."
        )

    face_gray = gray[fy : fy + fh, fx : fx + fw]

    # Qorong'ulik va haddan tashqari yorqinlik tekshiruvi
    face_mean = float(np.mean(face_gray))
    if face_mean < 45.0 or float(np.mean(gray)) < 40.0:
        raise PhotoValidationError(
            "Rasm juda qorong'u. Yorug'roq joyda olingan rasm yuboring."
        )
    if face_mean > 228.0 or float(np.mean(face_gray > 248)) > 0.45:
        raise PhotoValidationError(
            "Rasm juda yorqin (oqib ketgan). Me'yoriy yorug'likda olingan rasm yuboring."
        )

    # Loyqalik tekshiruvi (Laplacian variance)
    blur_score = float(cv2.Laplacian(face_gray, cv2.CV_64F).var())
    if blur_score < 28.0:
        raise PhotoValidationError("Rasm loyqa. Tiniqroq rasm yuboring.")

    # Bosh qiyshiqligi (roll > 10 deg) va yon burilishi (yaw)
    eye_dx = abs(lx - rx)
    if eye_dx > fw * 0.15:
        roll_angle = abs(math.degrees(math.atan2(ly_eye - ry_eye, lx - rx)))
        if roll_angle > 10.0:
            raise PhotoValidationError(
                "Bosh qiyshiq turibdi. To'g'ri qarab tushilgan rasm yuboring."
            )
        mid_eye_x = (rx + lx) / 2.0
        yaw_ratio = abs(nx - mid_eye_x) / eye_dx
        if yaw_ratio > 0.28:
            raise PhotoValidationError(
                "Bosh yon tomonga burilgan. Kameraga to'g'ri qarab tushilgan rasm yuboring."
            )

    # 3. Lokal fon olib tashlash (rembg) — yuz piksellari o'zgarmaydi!
    from rembg import remove
    session = _get_rembg_session()
    cutout = remove(img, session=session).convert("RGBA")
    _, bg_rgb = BG_COLORS.get(bg_key, BG_COLORS["white"])
    bg_canvas = Image.new("RGBA", (w, h), (*bg_rgb, 255))
    bg_canvas.paste(cutout, (0, 0), cutout)
    clean_rgb = bg_canvas.convert("RGB")

    # 4. 2x ichki render (708x944) -> aniq 3x4 (354x472 @ 300 dpi)
    left, top, crop_w, crop_h = _compute_3x4_crop_box(fx, fy, fw, fh, w, h)
    cropped = clean_rgb.crop((left, top, left + crop_w, top + crop_h))
    render_2x = cropped.resize((708, 944), Image.Resampling.LANCZOS)
    single = render_2x.resize((354, 472), Image.Resampling.LANCZOS)
    single.save(single_png_path, "PNG", dpi=(300, 300))

    # 5. 6 talik 10x15 sm varaq (1181 x 1772 px @ 300 dpi): 2 ustun x 3 qator
    sheet_w, sheet_h = 1181, 1772
    sheet = Image.new("RGB", (sheet_w, sheet_h), (255, 255, 255))
    tile = ImageOps.expand(single, border=2, fill="#cbd5e1").resize((354, 472), Image.Resampling.LANCZOS)
    for ry in [92, 650, 1208]:
        for cx in [157, 670]:
            sheet.paste(tile, (cx, ry))

    sheet.save(sheet_png_path, "PNG", dpi=(300, 300))
    sheet.save(sheet_pdf_path, "PDF", resolution=300.0)

    return {
        "single_size": single.size,
        "sheet_size": sheet.size,
        "blur_score": round(blur_score, 1),
        "eye_chin_px": round(eye_chin_px, 1),
        "crop_box": (left, top, crop_w, crop_h),
        "scaled_wh": (w, h),
        "face_box": (fx, fy, fw, fh),
    }


def verify_face_ssim(orig_input_path: str, out_3x4_path: str, meta: dict) -> float:
    """Asl rasmdagi yuz sohasini chiqish 3x4 rasmidagi yuz sohasi bilan SSIM orqali solishtiradi."""
    from skimage.metrics import structural_similarity as ssim

    with Image.open(orig_input_path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
    w, h = meta["scaled_wh"]
    if img.size != (w, h):
        img = img.resize((w, h), Image.Resampling.LANCZOS)

    left, top, crop_w, crop_h = meta["crop_box"]
    orig_3x4 = img.crop((left, top, left + crop_w, top + crop_h)).resize((354, 472), Image.Resampling.LANCZOS)
    with Image.open(out_3x4_path) as out_im:
        out_3x4 = out_im.convert("RGB")

    # Yuz ichki markaziy qutisi (fon tegmaydigan ichki yuz sohasi)
    fx, fy, fw, fh = meta["face_box"]
    sx = 354.0 / crop_w
    sy = 472.0 / crop_h
    x1 = max(0, int((fx - left + fw * 0.18) * sx))
    y1 = max(0, int((fy - top + fh * 0.18) * sy))
    x2 = min(354, int((fx - left + fw * 0.82) * sx))
    y2 = min(472, int((fy - top + fh * 0.82) * sy))

    a = np.array(orig_3x4.crop((x1, y1, x2, y2)))
    b = np.array(out_3x4.crop((x1, y1, x2, y2)))
    return float(ssim(a, b, channel_axis=2))


async def process_3x4_photo(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
    bg_key: str = "white",
) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _validate_and_process_sync,
        input_path,
        single_png_path,
        sheet_png_path,
        sheet_pdf_path,
        bg_key,
    )
