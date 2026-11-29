import os
import urllib.request
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter, ImageOps

print("Building symmetrical, perfectly aligned 2x3 banner...")

W, H = 1280, 720
canvas = Image.new("RGB", (W, H), color="#070912")

# Fon gradienti
bg = Image.new("RGB", (W, H), color="#070912")
d_bg = ImageDraw.Draw(bg)
d_bg.ellipse([(50, -50), (650, 350)], fill="#0f2b48")
d_bg.ellipse([(650, 350), (1250, 750)], fill="#3b0764")
d_bg.ellipse([(350, 150), (950, 550)], fill="#064e3b")
bg = bg.filter(ImageFilter.GaussianBlur(120))
canvas = Image.blend(canvas, bg, alpha=0.9)
draw = ImageDraw.Draw(canvas)

# Shriftlar
f_brand = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 26)
f_sub = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 15)
f_card_title = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 16)
f_badge = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 11)
f_desc = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 13)

# Header (Tepa qism)
draw.text((45, 22), "XOTIRA AI", fill="#00f2fe", font=f_brand)
draw.text((200, 24), "|   UNIVERSAL FOTO STUDIO", fill="#ffffff", font=f_brand)
draw.rounded_rectangle([(1030, 20), (1235, 58)], radius=12, fill="#0f172a", outline="#00f2fe", width=2)
draw.text((1052, 28), "6 TA AI XIZMAT", fill="#00f2fe", font=f_card_title)
draw.line([(45, 68), (1235, 68)], fill="#1e293b", width=2)

# O'lchamlar: 100% BIR XIL VA TARTIBLI (2 qator, 3 ustun)
col_w = 380
col_h = 295
img_w = 360
img_h = 195

headers = {'User-Agent': 'Mozilla/5.0'}
def load_or_fetch(url, fallback_path):
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            return Image.open(resp).convert("RGB")
    except Exception:
        if os.path.exists(fallback_path):
            return Image.open(fallback_path).convert("RGB")
        return Image.new("RGB", (img_w, img_h), color="#1e293b")

hero_family = r"C:\Users\Yutech\.gemini\antigravity\brain\9192671a-8f48-460f-86bf-ff60efb11a71\jonli_xotira_welcome_banner_1795512533289.jpg"
hero_avatar = r"C:\Users\Yutech\.gemini\antigravity\brain\9192671a-8f48-460f-86bf-ff60efb11a71\jonli_xotira_avatar_1795512225903.jpg"

# 1. KARTA: HD TINIQLASHTIRISH (Split Face)
c1_img = Image.open(hero_avatar).convert("RGB").resize((img_w, img_h), Image.Resampling.LANCZOS)
left1 = c1_img.crop((0, 0, img_w//2, img_h)).filter(ImageFilter.GaussianBlur(3))
right1 = c1_img.crop((img_w//2, 0, img_w, img_h)).filter(ImageFilter.UnsharpMask(radius=3, percent=220))
prev1 = Image.new("RGB", (img_w, img_h))
prev1.paste(left1, (0, 0))
prev1.paste(right1, (img_w//2, 0))
ImageDraw.Draw(prev1).line([(img_w//2, 0), (img_w//2, img_h)], fill="#00f2fe", width=4)

# 2. KARTA: RANGLI QILISH (Oilaviy surat)
c2_img = Image.open(hero_family).convert("RGB").resize((img_w, img_h), Image.Resampling.LANCZOS)
left2 = ImageOps.grayscale(c2_img.crop((0, 0, img_w//2, img_h))).convert("RGB")
right2 = c2_img.crop((img_w//2, 0, img_w, img_h))
right2 = ImageEnhance.Color(right2).enhance(1.5)
prev2 = Image.new("RGB", (img_w, img_h))
prev2.paste(left2, (0, 0))
prev2.paste(right2, (img_w//2, 0))
ImageDraw.Draw(prev2).line([(img_w//2, 0), (img_w//2, img_h)], fill="#ff3366", width=4)

# 3. KARTA: FONNI O'CHIRISH (Haqiqiy model shaffof shaxmat fonda)
c3_src = load_or_fetch("https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=500&q=80", hero_avatar).resize((img_w, img_h), Image.Resampling.LANCZOS)
chk = Image.new("RGB", (img_w, img_h), color="#ffffff")
d_chk = ImageDraw.Draw(chk)
for y in range(0, img_h, 14):
    for x in range(0, img_w, 14):
        if (x//14 + y//14) % 2 == 0:
            d_chk.rectangle([(x, y), (x+14, y+14)], fill="#cbd5e1")
mask3 = Image.new("L", (img_w, img_h), 0)
ImageDraw.Draw(mask3).ellipse([(img_w//4, 10), (img_w*3//4, img_h+30)], fill=255)
prev3 = chk.copy()
prev3.paste(c3_src, (0, 0), mask3)
ImageDraw.Draw(prev3).ellipse([(img_w//4, 10), (img_w*3//4, img_h+30)], outline="#10b981", width=4)

# 4. KARTA: 3x4 PASPORT FORMAT (Kostyumli portret)
c4_src = load_or_fetch("https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=500&q=80", hero_avatar)
w_s, h_s = c4_src.size
crop_h = min(h_s, int(w_s * 4 / 3))
crop_w = int(crop_h * 3 / 4)
c4_crop = c4_src.crop(((w_s-crop_w)//2, (h_s-crop_h)//4, (w_s+crop_w)//2, (h_s-crop_h)//4 + crop_h)).resize((125, 165), Image.Resampling.LANCZOS)
c4_crop = ImageOps.expand(c4_crop, border=2, fill="#94a3b8")
prev4 = Image.new("RGB", (img_w, img_h), color="#f1f5f9")
prev4.paste(c4_crop, (40, 15))
prev4.paste(c4_crop, (195, 15))
d4 = ImageDraw.Draw(prev4)
d4.rectangle([(15, 8), (img_w-15, img_h-8)], outline="#f59e0b", width=2)
d4.text((48, 172), "35 x 45 mm", fill="#64748b", font=f_badge)
d4.text((203, 172), "35 x 45 mm", fill="#64748b", font=f_badge)

# 5. KARTA: ANIME & ART STILI
c5_src = load_or_fetch("https://images.unsplash.com/photo-1578632767115-351597cf2477?w=500&q=80", hero_avatar).resize((img_w, img_h), Image.Resampling.LANCZOS)
prev5 = c5_src.filter(ImageFilter.EDGE_ENHANCE_MORE)
prev5 = ImageEnhance.Color(prev5).enhance(1.6)

# 6. KARTA: JONLI HARAKAT (GIF)
c6_src = load_or_fetch("https://images.unsplash.com/photo-1517841905240-472988babdf9?w=500&q=80", hero_avatar).resize((img_w, img_h), Image.Resampling.LANCZOS)
prev6 = c6_src.copy()
d6 = ImageDraw.Draw(prev6)
d6.ellipse([(img_w//2 - 35, img_h//2 - 35), (img_w//2 + 35, img_h//2 + 35)], fill="#0f172aee", outline="#8b5cf6", width=3)
d6.polygon([(img_w//2 - 10, img_h//2 - 16), (img_w//2 + 16, img_h//2), (img_w//2 - 10, img_h//2 + 16)], fill="#ffffff")
for r in [55, 78, 100]:
    d6.arc([(img_w//2 - r, img_h//2 - r), (img_w//2 + r, img_h//2 + r)], start=210, end=330, fill="#a855f7", width=3)
    d6.arc([(img_w//2 - r, img_h//2 - r), (img_w//2 + r, img_h//2 + r)], start=30, end=150, fill="#a855f7", width=3)

# 6 TA TARTIBLI KARTANI JOYLASH
cards_data = [
    (prev1, "1. HD TINIQLASHTIRISH", "Xira va eski yuzlarni tiniq qilish", "HD RESTORE", "#00f2fe"),
    (prev2, "2. RANGLI QILISH", "Oq-qoradan tabiiy rangga o'tkazish", "COLORIZE", "#ff3366"),
    (prev3, "3. FONNI O'CHIRISH", "Orqa fonni tozalab PNG qilish", "REMOVE BG", "#10b981"),
    (prev4, "4. 3x4 PASPORT FORMAT", "Hujjatlar uchun tayyor 6 talik varaq", "PASSPORT", "#f59e0b"),
    (prev5, "5. ANIME & ART STILI", "Suratni qahramonga aylantirish", "ANIME ART", "#ec4899"),
    (prev6, "6. JONLI HARAKAT", "Suratdan animatsion GIF qilish", "MOTION GIF", "#8b5cf6")
]

cols_x = [45, 450, 855]
rows_y = [85, 400]

idx = 0
for r, y in enumerate(rows_y):
    for c, x in enumerate(cols_x):
        if idx >= len(cards_data):
            break
        img_thumb, title, desc, badge_txt, col = cards_data[idx]
        
        # 1. Karta chegarasi (100% bir xil o'lcham va bir xil radius)
        draw.rounded_rectangle([(x, y), (x + col_w, y + col_h)], radius=14, fill="#0c1222", outline=col, width=2)
        
        # 2. Rasm (100% bir xil o'lcham: 360x195)
        canvas.paste(img_thumb, (x + 10, y + 10))
        
        # 3. Badge (stiker-nishon)
        b_w = 95
        draw.rounded_rectangle([(x + 12, y + img_h + 18), (x + 12 + b_w, y + img_h + 40)], radius=6, fill="#070a14", outline=col, width=1)
        draw.text((x + 18, y + img_h + 21), badge_txt, fill=col, font=f_badge)
        
        # 4. Sarlavha
        draw.text((x + 115, y + img_h + 20), title, fill="#ffffff", font=f_card_title)
        
        # 5. Izoh
        draw.text((x + 14, y + img_h + 50), desc, fill="#94a3b8", font=f_desc)
        
        idx += 1

# Saqlash
out_desktop = r"c:\Users\Yutech\Desktop\welcome.jpg"
out_bot = r"c:\Users\Yutech\Desktop\IT\FrontEnd\bot\welcome.jpg"
canvas.save(out_desktop, "JPEG", quality=96)
canvas.save(out_bot, "JPEG", quality=96)
print("SYMMETRICAL_ORDERLY_BANNER_OK")
