import math
from PIL import Image, ImageDraw


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    hx = hx.lstrip("#")
    return tuple(int(hx[i : i + 2], 16) for i in (0, 2, 4))


def _draw_corners(d: ImageDraw.ImageDraw, W: int, H: int, m: int, cs: int, col: str, lw: int):
    for x, y, dx, dy in [(m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)]:
        d.line([(x, y), (x + dx * cs, y)], fill=col, width=lw)
        d.line([(x, y), (x, y + dy * cs)], fill=col, width=lw)


def draw_klassik_oltin(canvas: Image.Image, colors: dict):
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m1, m2 = int(min(W, H) * 0.038), int(min(W, H) * 0.052)
    bw1 = max(3, int(min(W, H) * 0.004))
    bw2 = max(2, int(min(W, H) * 0.002))
    d.rectangle([(m1, m1), (W - m1, H - m1)], outline=colors["frame_outer"], width=bw1)
    d.rectangle([(m2, m2), (W - m2, H - m2)], outline=colors["frame_inner"], width=bw2)
    _draw_corners(d, W, H, int(min(W, H) * 0.066), int(min(W, H) * 0.065), colors["ornament"], bw1)


def draw_adras(canvas: Image.Image, colors: dict):
    """Chetlarida ikat/adras zigzag hoshiya."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    band = int(min(W, H) * 0.045)
    step = max(24, int(min(W, H) * 0.03))
    palette = [colors["frame_outer"], colors["frame_inner"], colors["ornament"]]
    # Chap va o'ng adras zigzag hoshiya
    for y in range(0, H, step):
        col = palette[(y // step) % len(palette)]
        d.polygon([(0, y), (band, y + step // 2), (0, y + step)], fill=col)
        d.polygon([(W, y), (W - band, y + step // 2), (W, y + step)], fill=col)
    m = band + 14
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=3)


def draw_registon(canvas: Image.Image, colors: dict):
    """Tepada tilsimli (maiolika) arka va geometrik plitka bo'lagi."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.04)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=5)
    d.rectangle([(m + 10, m + 10), (W - m - 10, H - m - 10)], outline=colors["ornament"], width=2)
    # Tepada geometrik maiolika arka
    arch_w = int(W * 0.42)
    arch_h = int(H * 0.06)
    cx = W // 2
    d.arc([(cx - arch_w // 2, m + 12), (cx + arch_w // 2, m + 12 + arch_h * 2)], start=180, end=360, fill=colors["frame_inner"], width=4)
    for ox in range(-2, 3):
        px = cx + ox * int(W * 0.08)
        py = m + 22
        r = 10
        d.polygon([(px, py - r), (px + r, py), (px, py + r), (px - r, py)], fill=colors["ornament"])


def draw_bodom(canvas: Image.Image, colors: dict):
    """To'q yashil ustida oltin bodom (paisley) burchak naqshlari."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.042)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=4)
    d.rectangle([(m + 12, m + 12), (W - m - 12, H - m - 12)], outline=colors["frame_inner"], width=2)
    r = int(min(W, H) * 0.04)
    for x, y, dx, dy in [(m + 38, m + 38, 1, 1), (W - m - 38, m + 38, -1, 1), (m + 38, H - m - 38, 1, -1), (W - m - 38, H - m - 38, -1, -1)]:
        d.ellipse([(x - r, y - r // 2), (x + r, y + r // 2)], outline=colors["ornament"], width=3)
        d.ellipse([(x + dx * r // 2 - r // 3, y + dy * r // 2 - r // 3), (x + dx * r // 2 + r // 3, y + dy * r // 2 + r // 3)], fill=colors["ornament"])


def draw_oq_atirgul(canvas: Image.Image, colors: dict):
    """Yumshoq pushti va shalfey yashil burchak gul shoxlari."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.045)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_inner"], width=3)
    r = int(min(W, H) * 0.028)
    for x, y, dx, dy in [(m + 30, m + 30, 1, 1), (W - m - 30, m + 30, -1, 1), (m + 30, H - m - 30, 1, -1), (W - m - 30, H - m - 30, -1, -1)]:
        # Shoxchalar va atirgul doiralari
        d.line([(x, y), (x + dx * r * 3, y)], fill=colors["frame_inner"], width=3)
        d.line([(x, y), (x, y + dy * r * 3)], fill=colors["frame_inner"], width=3)
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=colors["frame_outer"])
        d.ellipse([(x - r // 2, y - r // 2), (x + r // 2, y + r // 2)], fill=colors["ornament"])


def draw_minimal_oq(canvas: Image.Image, colors: dict):
    """Oq fon, nozik chiziq, ko'p bo'sh joy."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.055)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=2)
    d.line([(W // 2 - 80, int(H * 0.085)), (W // 2 + 80, int(H * 0.085))], fill=colors["ornament"], width=2)
    d.line([(W // 2 - 80, int(H * 0.905)), (W // 2 + 80, int(H * 0.905))], fill=colors["ornament"], width=2)


def draw_qirmizi_kecha(canvas: Image.Image, colors: dict):
    """Bordo fon, rose gold nozik ornament."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.042)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=3)
    d.rectangle([(m + 14, m + 14), (W - m - 14, H - m - 14)], outline=colors["frame_inner"], width=1)
    _draw_corners(d, W, H, m + 26, int(min(W, H) * 0.05), colors["ornament"], 3)


def draw_moviy_osmon(canvas: Image.Image, colors: dict):
    """Och moviy fon, oq yumshoq to'lqin shakllari."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    # Tepa va pastda yumshoq oq bulut/to'lqin
    for i in range(0, W + 160, 140):
        d.ellipse([(i - 90, -50), (i + 90, 80)], fill=colors["frame_inner"])
        d.ellipse([(i - 90, H - 80), (i + 90, H + 50)], fill=colors["frame_inner"])
    m = int(min(W, H) * 0.048)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=2)


def draw_girih(canvas: Image.Image, colors: dict):
    """To'q ko'k fonda aniq hisoblangan 8 qirrali girih yulduz polosasi."""
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)
    m = int(min(W, H) * 0.04)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=3)
    # Tepa va pastda girih 8-qirrali yulduzlar qatori
    step = int(W * 0.09)
    r_out = int(step * 0.34)
    r_in = int(r_out * 0.45)
    for y_band in [m + r_out + 12, H - m - r_out - 12]:
        for cx in range(m + step, W - m - step // 2, step):
            pts = []
            for k in range(16):
                ang = k * math.pi / 8.0
                r = r_out if k % 2 == 0 else r_in
                pts.append((cx + r * math.cos(ang), y_band + r * math.sin(ang)))
            d.polygon(pts, outline=colors["ornament"], fill=None)


def draw_sharq_oqshomi(canvas: Image.Image, colors: dict):
    """Quyosh botishi gradienti (to'q sariq -> binafsha) va pastda gumbaz-minora silueti."""
    W, H = canvas.size
    top_rgb = _hex_to_rgb("#C2410C")
    bot_rgb = _hex_to_rgb("#3B0764")
    # Tezkor vertikal gradient chizish
    d = ImageDraw.Draw(canvas)
    for y in range(H):
        t = y / max(1, H - 1)
        r = int(top_rgb[0] * (1 - t) + bot_rgb[0] * t)
        g = int(top_rgb[1] * (1 - t) + bot_rgb[1] * t)
        b = int(top_rgb[2] * (1 - t) + bot_rgb[2] * t)
        d.line([(0, y), (W, y)], fill=(r, g, b))

    # Pastda gumbaz va minora vektor silueti
    sil = "#1E0536"
    base_y = H
    dome_y = int(H * 0.93)
    d.rectangle([(0, dome_y + 20), (W, base_y)], fill=sil)
    # Markaziy gumbaz
    gw = int(W * 0.18)
    d.chord([(W // 2 - gw, dome_y - gw // 2), (W // 2 + gw, dome_y + gw)], 180, 360, fill=sil)
    # Yon minoralar
    mw = int(W * 0.03)
    for mx in [int(W * 0.16), int(W * 0.84)]:
        d.rectangle([(mx - mw // 2, int(H * 0.85)), (mx + mw // 2, base_y)], fill=sil)
        d.polygon([(mx - mw, int(H * 0.85)), (mx, int(H * 0.81)), (mx + mw, int(H * 0.85))], fill=sil)

    m = int(min(W, H) * 0.04)
    d.rectangle([(m, m), (W - m, H - m)], outline=colors["frame_outer"], width=3)


ORNAMENT_DRAWERS = {
    "klassik_oltin": draw_klassik_oltin,
    "adras": draw_adras,
    "registon": draw_registon,
    "bodom": draw_bodom,
    "oq_atirgul": draw_oq_atirgul,
    "minimal_oq": draw_minimal_oq,
    "qirmizi_kecha": draw_qirmizi_kecha,
    "moviy_osmon": draw_moviy_osmon,
    "girih": draw_girih,
    "sharq_oqshomi": draw_sharq_oqshomi,
}
