import asyncio
import gc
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

_ORT_SESSION = None
_YUNET_PATH = os.path.join(os.path.dirname(__file__), "assets", "face_detection_yunet_2023mar.onnx")
_U2NETP_PATH = os.path.join(os.path.dirname(__file__), "assets", "models", "u2netp.onnx")

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "HEIC"}

BG_COLORS = {
    "white": ("Oq", (255, 255, 255)),
    "blue": ("Ko'k", (74, 144, 217)),
    "yellow": ("Sariq", (229, 160, 29)),
}


class PhotoValidationError(Exception):
    """Foydalanuvchi rasmi 3x4 talablariga javob bermaganda aniq sabab qaytaradi."""


class SuitRejectedError(PhotoValidationError):
    """Kostyum rejimida rasm tabiiy chiqmasligi aniqlanganda."""


def _get_rembg_session():
    global _ORT_SESSION
    if _ORT_SESSION is None:
        if not os.path.exists(_U2NETP_PATH):
            raise RuntimeError(f"Fon olib tashlash modeli topilmadi: {_U2NETP_PATH}")
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.enable_mem_pattern = False
        opts.enable_cpu_mem_arena = False
        _ORT_SESSION = ort.InferenceSession(
            _U2NETP_PATH,
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
    return _ORT_SESSION


def _remove_bg_u2netp(img: Image.Image) -> Image.Image:
    """rembg kutubxonasiz to'g'ridan-to'g'ri onnxruntime orqali fonni olib tashlaydi (kam RAM)."""
    session = _get_rembg_session()
    im = img.convert("RGB").resize((320, 320), Image.Resampling.LANCZOS)
    im_ary = np.asarray(im, dtype=np.float32)
    max_val = float(np.max(im_ary))
    if max_val > 1e-6:
        im_ary = im_ary / max_val

    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    im_ary = (im_ary - mean) / std
    inp = np.expand_dims(im_ary.transpose((2, 0, 1)), 0).astype(np.float32)

    input_name = session.get_inputs()[0].name
    ort_outs = session.run(None, {input_name: inp})
    pred = ort_outs[0][:, 0, :, :]
    ma = float(np.max(pred))
    mi = float(np.min(pred))
    pred = (pred - mi) / max(ma - mi, 1e-6)
    pred = np.squeeze(pred)

    mask = Image.fromarray((np.clip(pred, 0.0, 1.0) * 255.0).astype(np.uint8), mode="L")
    mask = mask.resize(img.size, Image.Resampling.LANCZOS)

    cutout = img.convert("RGBA")
    cutout.putalpha(mask)
    return cutout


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
    if max(w, h) > 800:
        scale = 800 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        w, h = img.size

    if min(w, h) < 150:
        raise PhotoValidationError("Rasm o'lchami juda kichik. Sifatliroq rasm yuboring.")

    # 2. Yuz aniqlash va sifat tekshiruvlari (OpenCV YuNet)
    cv_rgb = np.array(img)
    cv_bgr = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2GRAY)

    faces = _detect_faces_yunet(cv_bgr, score_threshold=0.60)

    if len(faces) == 0:
        raise PhotoValidationError(
            "Yuz aniqlanmadi. Iltimos, yuzingiz aniq ko'rinadigan, to'g'ri qaragan rasm yuboring."
        )
    if len(faces) > 1:
        raise PhotoValidationError(
            f"Rasmda {len(faces)} ta odam bor. 3x4 hujjat foto uchun faqat 1 kishi bo'lishi kerak."
        )

    face = faces[0]
    score = float(face[-1])
    if score < 0.65:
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
    if eye_chin_px < 35 or fw < w * 0.10:
        raise PhotoValidationError(
            "Yuz juda kichik yoki uzoqdan olingan. Yaqinroq tushilgan rasm yuboring."
        )

    face_gray = gray[fy : fy + fh, fx : fx + fw]

    # Qorong'ulik va haddan tashqari yorqinlik tekshiruvi
    face_mean = float(np.mean(face_gray))
    if face_mean < 35.0 or float(np.mean(gray)) < 30.0:
        raise PhotoValidationError(
            "Rasm juda qorong'u. Yorug'roq joyda olingan rasm yuboring."
        )
    if face_mean > 238.0 or float(np.mean(face_gray > 250)) > 0.55:
        raise PhotoValidationError(
            "Rasm juda yorqin (oqib ketgan). Me'yoriy yorug'likda olingan rasm yuboring."
        )

    # Loyqalik tekshiruvi (Laplacian variance)
    blur_score = float(cv2.Laplacian(face_gray, cv2.CV_64F).var())
    if blur_score < 18.0:
        raise PhotoValidationError("Rasm loyqa. Tiniqroq rasm yuboring.")

    # Bosh qiyshiqligi (roll > 18 deg) va yon burilishi (yaw)
    eye_dx = abs(lx - rx)
    if eye_dx > fw * 0.15:
        roll_angle = abs(math.degrees(math.atan2(ly_eye - ry_eye, lx - rx)))
        if roll_angle > 18.0:
            raise PhotoValidationError(
                "Bosh juda qiyshiq turibdi. To'g'ri qarab tushilgan rasm yuboring."
            )
        mid_eye_x = (rx + lx) / 2.0
        yaw_ratio = abs(nx - mid_eye_x) / eye_dx
        if yaw_ratio > 0.40:
            raise PhotoValidationError(
                "Bosh yon tomonga burilgan. Kameraga to'g'ri qarab tushilgan rasm yuboring."
            )

    # 3. Lokal fon olib tashlash (onnxruntime u2netp) — yuz piksellari o'zgarmaydi!
    cutout = _remove_bg_u2netp(img)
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

    # 5. 9 talik 10x15 sm varaq (1181 x 1772 px @ 300 dpi): 3 ustun x 3 qator
    sheet_w, sheet_h = 1181, 1772
    sheet = Image.new("RGB", (sheet_w, sheet_h), (255, 255, 255))
    tile_w, tile_h = 340, 453
    tile = single.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
    tile = ImageOps.expand(tile, border=2, fill="#94a3b8").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
    cols_x = [50, 420, 790]
    rows_y = [110, 658, 1206]
    for ry in rows_y:
        for cx in cols_x:
            sheet.paste(tile, (cx, ry))

    sheet.save(sheet_png_path, "PNG", dpi=(300, 300))
    sheet.save(sheet_pdf_path, "PDF", resolution=300.0)
    gc.collect()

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


def load_ready_suits(gender: str | None = None) -> list[dict]:
    import json
    mpath = os.path.join(os.path.dirname(__file__), "assets", "suits", "manifest.json")
    if not os.path.exists(mpath):
        return []
    with open(mpath, "r", encoding="utf-8") as f:
        suits = [s for s in json.load(f).get("suits", []) if s.get("ready")]
    if gender:
        suits = [s for s in suits if s.get("gender") == gender]
    return suits


def _compose_suit_sync(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
    suit_id: str,
    bg_key: str = "white",
) -> dict:
    from PIL import ImageEnhance, ImageFilter

    # 1. Asosiy tekshiruvlar (yuz, o'lcham, yorug'lik, loyqalik)
    try:
        with Image.open(input_path) as raw_img:
            fmt = (raw_img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise PhotoValidationError("Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring.")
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

    cv_rgb = np.array(img)
    cv_bgr = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(cv_rgb, cv2.COLOR_RGB2GRAY)

    faces = _detect_faces_yunet(cv_bgr, score_threshold=0.72)
    if len(faces) == 0:
        raise PhotoValidationError("Yuz topilmadi. Yuzingiz aniq ko'rinadigan rasm yuboring.")
    if len(faces) > 1:
        raise PhotoValidationError(f"Rasmda {len(faces)} ta odam bor. Faqat 1 kishi bo'lishi kerak.")

    face = faces[0]
    fx, fy, fw, fh = [max(0, int(v)) for v in face[:4]]
    fw = min(fw, w - fx)
    fh = min(fh, h - fy)
    rx, ry_eye, lx, ly_eye, nx = float(face[4]), float(face[5]), float(face[6]), float(face[7]), float(face[8])

    if ((fy + fh) - (ry_eye + ly_eye) / 2.0) < config.MIN_EYE_CHIN_PX or fw < w * 0.14:
        raise PhotoValidationError("Yuz juda kichik yoki uzoqdan olingan. Yaqinroq tushilgan rasm yuboring.")

    face_gray = gray[fy : fy + fh, fx : fx + fw]
    face_mean = float(np.mean(face_gray))
    if face_mean < 45.0 or face_mean > 228.0:
        raise PhotoValidationError("Rasm yorug'ligi me'yorida emas.")
    if float(cv2.Laplacian(face_gray, cv2.CV_64F).var()) < 28.0:
        raise PhotoValidationError("Rasm loyqa. Tiniqroq rasm yuboring.")

    # Kostyum rejimi uchun qo'shimcha qat'iy tekshiruvlar
    eye_dx = abs(lx - rx)
    if eye_dx > fw * 0.15:
        roll_angle = abs(math.degrees(math.atan2(ly_eye - ry_eye, lx - rx)))
        yaw_ratio = abs(nx - (rx + lx) / 2.0) / eye_dx
        if roll_angle > 10.0 or yaw_ratio > 0.18:
            raise SuitRejectedError("Bu rasmda kostyum tabiiy chiqmaydi. Oddiy 3x4 qilish yoki boshqa rasm yuboring.")

    if fx < w * 0.06 or (fx + fw) > w * 0.94 or (fy + fh) > h * 0.85:
        raise SuitRejectedError("Bu rasmda kostyum tabiiy chiqmaydi. Oddiy 3x4 qilish yoki boshqa rasm yuboring.")

    # 2. Bosh + bo'yin segmentatsiyasi
    cutout = _remove_bg_u2netp(img)

    # Bo'yin ostida yetarli segmentatsiya borligini tekshirish
    alpha_arr = np.array(cutout.split()[3])
    neck_y1 = min(h - 1, fy + fh)
    neck_y2 = min(h, fy + fh + max(12, int(fh * 0.22)))
    neck_roi = alpha_arr[neck_y1:neck_y2, int(fx + fw * 0.25) : int(fx + fw * 0.75)]
    if neck_roi.size == 0 or float(np.mean(neck_roi > 100)) < 0.50:
        raise SuitRejectedError("Bu rasmda kostyum tabiiy chiqmaydi. Oddiy 3x4 qilish yoki boshqa rasm yuboring.")

    # Eski kiyim va tasodifiy chekka dog'larni kesib tashlash:
    # 1) Faqat eng katta bog'langan komponentni (bosh+tana) qoldirish (chekka dog'lar yo'qoladi)
    bin_a = (alpha_arr > 40).astype(np.uint8)
    num_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(bin_a, connectivity=8)
    if num_lbl > 1:
        largest_lbl = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        alpha_arr = np.where(labels == largest_lbl, alpha_arr, 0).astype(np.uint8)

    # 2) Bo'yin chizig'idan pastdagi eski kiyimlarni silliq kesib tashlash (faqat bosh + bo'yin qoladi)
    cut_y = min(h, fy + fh + max(18, int(fh * 0.26)))
    fade_h = max(10, int(fh * 0.06))
    for yy in range(max(0, cut_y - fade_h), h):
        if yy >= cut_y:
            alpha_arr[yy, :] = 0
        else:
            factor = (cut_y - yy) / float(fade_h)
            alpha_arr[yy, :] = (alpha_arr[yy, :] * factor).astype(np.uint8)

    # 3) Bo'yin yonlaridagi keng eski yelkalarni ham kesish (faqat yuz+bo'yin enida qoldirish)
    neck_half_w = int(fw * 0.48)
    cx_face = int(fx + fw / 2.0)
    for yy in range(min(h, fy + int(fh * 0.88)), cut_y):
        alpha_arr[yy, : max(0, cx_face - neck_half_w)] = 0
        alpha_arr[yy, min(w, cx_face + neck_half_w) :] = 0

    cutout.putalpha(Image.fromarray(alpha_arr))

    # 3. Fon + bosh/bo'yin qatlami (chekka halo decontaminate)
    _, bg_rgb = BG_COLORS.get(bg_key, BG_COLORS["white"])
    composed = Image.new("RGBA", (w, h), (*bg_rgb, 255))
    composed.paste(cutout, (0, 0), cutout)

    # 4. Iyak/bo'yin tagiga yumshoq tabiiy soya
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    from PIL import ImageDraw
    sd = ImageDraw.Draw(shadow)
    sd.ellipse(
        [(int(fx + fw * 0.1), int(fy + fh * 0.92)), (int(fx + fw * 0.9), int(fy + fh * 1.18))],
        fill=(0, 0, 0, 42),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(6, int(fw * 0.06))))
    composed = Image.alpha_composite(composed, shadow)

    # 5. Kostyum assetini joylashtirish (faqat kostyum qatlamiga yorug'lik moslash)
    suits = load_ready_suits()
    suit_meta = next((s for s in suits if s["id"] == suit_id), suits[0] if suits else None)
    if not suit_meta:
        raise PhotoValidationError("Kostyum asseti topilmadi.")
    suit_path = os.path.join(os.path.dirname(__file__), suit_meta["path"])
    with Image.open(suit_path) as s_im:
        suit_rgba = s_im.convert("RGBA")

    # Yuz yorug'ligiga mos yumshoq yorug'lik moslash (faqat kostyumga!)
    bright_factor = max(0.85, min(1.15, face_mean / 145.0))
    s_rgb = ImageEnhance.Brightness(suit_rgba.convert("RGB")).enhance(bright_factor)
    suit_rgba = Image.merge("RGBA", (*s_rgb.split(), suit_rgba.split()[3]))

    # Yuz/yelka proporsiyasi bo'yicha masshtab va joylashuv (bo'yin >= 10px yoqa ichida)
    sw, sh = suit_rgba.size
    target_sw = int(fw * 2.55)
    target_sh = int(sh * (target_sw / sw))
    suit_resized = suit_rgba.resize((target_sw, target_sh), Image.Resampling.LANCZOS)

    neck_cx, neck_cy = suit_meta.get("neck_center_xy", [0.5, 0.14])
    suit_x = int(round((fx + fw / 2.0) - target_sw * neck_cx))
    # Bo'yin chizig'i yoqa teshigi ostida kamida 12px ortiq turishi uchun
    suit_y = int(round((fy + fh) + max(10, int(fh * 0.08)) - target_sh * neck_cy))

    composed.paste(suit_resized, (suit_x, suit_y), suit_resized)
    clean_rgb = composed.convert("RGB")

    # 6. 2x ichki render -> 354x472 px (300 dpi) + 6 talik 10x15 varaq (PNG+PDF)
    left, top, crop_w, crop_h = _compute_3x4_crop_box(fx, fy, fw, fh, w, h)
    cropped = clean_rgb.crop((left, top, left + crop_w, top + crop_h))
    single = cropped.resize((708, 944), Image.Resampling.LANCZOS).resize((354, 472), Image.Resampling.LANCZOS)
    single.save(single_png_path, "PNG", dpi=(300, 300))

    sheet = Image.new("RGB", (1181, 1772), (255, 255, 255))
    tile = ImageOps.expand(single, border=2, fill="#cbd5e1").resize((354, 472), Image.Resampling.LANCZOS)
    for ry in [92, 650, 1208]:
        for cx in [157, 670]:
            sheet.paste(tile, (cx, ry))
    sheet.save(sheet_png_path, "PNG", dpi=(300, 300))
    sheet.save(sheet_pdf_path, "PDF", resolution=300.0)
    gc.collect()

    return {
        "single_size": single.size,
        "sheet_size": sheet.size,
        "crop_box": (left, top, crop_w, crop_h),
        "scaled_wh": (w, h),
        "face_box": (fx, fy, fw, fh),
    }


async def process_suit_3x4_photo(
    input_path: str,
    single_png_path: str,
    sheet_png_path: str,
    sheet_pdf_path: str,
    suit_id: str,
    bg_key: str = "white",
) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _compose_suit_sync,
        input_path,
        single_png_path,
        sheet_png_path,
        sheet_pdf_path,
        suit_id,
        bg_key,
    )


def _process_pro_doc_sync(input_path: str, out_png_path: str, doc_type: str = "greencard") -> dict:
    """Green Card (600x600 px) yoki Shengen/Visa (35x45 mm = 413x531 px) hujjat rasmini tayyorlaydi."""
    try:
        with Image.open(input_path) as raw_img:
            fmt = (raw_img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise PhotoValidationError("Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring.")
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
    except PhotoValidationError:
        raise
    except Exception:
        raise PhotoValidationError("Rasmni o'qib bo'lmadi. Iltimos, boshqa rasm yuboring.")

    w, h = img.size
    if max(w, h) > 800:
        scale = 800 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        w, h = img.size

    cv_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    faces = _detect_faces_yunet(cv_bgr, score_threshold=0.60)
    if len(faces) == 0:
        raise PhotoValidationError("Yuz aniqlanmadi. To'g'ri qaragan aniq rasm yuboring.")
    if len(faces) > 1:
        raise PhotoValidationError(f"Rasmda {len(faces)} ta odam bor. Faqat 1 kishi bo'lishi kerak.")

    fx, fy, fw, fh = [max(0, int(v)) for v in faces[0][:4]]
    fw = min(fw, w - fx)
    fh = min(fh, h - fy)

    cutout = _remove_bg_u2netp(img)
    bg_canvas = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    bg_canvas.paste(cutout, (0, 0), cutout)
    clean_rgb = bg_canvas.convert("RGB")

    est_head_h = fh / 0.72
    if doc_type == "greencard":
        target_w, target_h = 600, 600
        crop_h = int(round(est_head_h / 0.58))
        crop_w = crop_h
    else:
        # Visa / Shengen 35x45 mm @ 300 dpi
        target_w, target_h = 413, 531
        crop_h = int(round(est_head_h / 0.70))
        crop_w = int(round(crop_h * (413.0 / 531.0)))

    if crop_w > w or crop_h > h:
        lim = min(w / crop_w, h / crop_h)
        crop_w = int(crop_w * lim)
        crop_h = int(crop_h * lim)

    left = max(0, min(int(round((fx + fw / 2.0) - crop_w / 2.0)), w - crop_w))
    top = max(0, min(int(round(fy - crop_h * 0.16)), h - crop_h))

    cropped = clean_rgb.crop((left, top, left + crop_w, top + crop_h))
    final_img = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
    final_img.save(out_png_path, "PNG", dpi=(300, 300))
    gc.collect()
    return {"size": (target_w, target_h), "doc_type": doc_type}


async def process_pro_document_photo(input_path: str, out_png_path: str, doc_type: str = "greencard") -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _process_pro_doc_sync, input_path, out_png_path, doc_type)


def _process_business_portrait_sync(input_path: str, out_png_path: str, style: str = "studio") -> dict:
    """Oddiy rasmni studiya chirog'i va zamonaviy fon bilan Biznes Portretga aylantiradi."""
    from PIL import ImageEnhance, ImageFilter

    try:
        with Image.open(input_path) as raw_img:
            fmt = (raw_img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise PhotoValidationError("Faqat JPEG, PNG, WebP yoki HEIC formatidagi rasm yuboring.")
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
    except PhotoValidationError:
        raise
    except Exception:
        raise PhotoValidationError("Rasmni o'qib bo'lmadi. Iltimos, boshqa rasm yuboring.")

    w, h = img.size
    if max(w, h) > 800:
        scale = 800 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        w, h = img.size

    cv_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    faces = _detect_faces_yunet(cv_bgr, score_threshold=0.60)
    if len(faces) == 0:
        raise PhotoValidationError("Yuz aniqlanmadi. Yuzingiz aniq ko'rinadigan rasm yuboring.")

    fx, fy, fw, fh = [max(0, int(v)) for v in faces[0][:4]]

    # 1. Fonni olib tashlash + studiya yorug'ligi va aniqlik
    cutout = _remove_bg_u2netp(img)
    fg_rgb = cutout.convert("RGB")
    fg_rgb = ImageEnhance.Contrast(fg_rgb).enhance(1.10)
    fg_rgb = ImageEnhance.Color(fg_rgb).enhance(1.06)
    fg_rgb = ImageEnhance.Sharpness(fg_rgb).enhance(1.18)
    cutout = Image.merge("RGBA", (*fg_rgb.split(), cutout.split()[3]))

    # 2. Portret kesish (4:5 nisbat, 1024x1280)
    est_head_h = fh / 0.72
    crop_h = int(round(est_head_h / 0.36))
    crop_w = int(round(crop_h * 0.8))
    if crop_w > w or crop_h > h:
        lim = min(w / crop_w, h / crop_h)
        crop_w = int(crop_w * lim)
        crop_h = int(crop_h * lim)
    left = max(0, min(int(round((fx + fw / 2.0) - crop_w / 2.0)), w - crop_w))
    top = max(0, min(int(round(fy - crop_h * 0.20)), h - crop_h))
    fg_cropped = cutout.crop((left, top, left + crop_w, top + crop_h)).resize((1024, 1280), Image.Resampling.LANCZOS)

    # 3. Studiya / Ofis radial gradient fon (kichik o'lchamda hisoblab kattalashtirish — kam RAM)
    palettes = {
        "studio": ((58, 66, 82), (22, 26, 34)),
        "office": ((74, 96, 122), (28, 38, 52)),
        "warm": ((92, 76, 68), (34, 28, 26)),
    }
    c_in, c_out = palettes.get(style, palettes["studio"])
    yy, xx = np.mgrid[0:320, 0:256]
    dist = np.sqrt(((xx - 128) / 140.0) ** 2 + ((yy - 120) / 180.0) ** 2)
    t = np.clip(dist, 0.0, 1.0)[..., None]
    bg_arr = (np.array(c_in) * (1.0 - t) + np.array(c_out) * t).astype(np.uint8)
    bg = Image.fromarray(bg_arr, mode="RGB").resize((1024, 1280), Image.Resampling.BILINEAR).convert("RGBA")

    bg.paste(fg_cropped, (0, 0), fg_cropped)
    bg.convert("RGB").save(out_png_path, "PNG", dpi=(300, 300))
    gc.collect()
    return {"size": (1024, 1280), "style": style}


async def process_business_portrait(input_path: str, out_png_path: str, style: str = "studio") -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _process_business_portrait_sync, input_path, out_png_path, style)
