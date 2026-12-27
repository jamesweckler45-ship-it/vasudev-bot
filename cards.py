from datetime import datetime
from io import BytesIO
import math
import random
import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter


# High-resolution Telegram alert card. Keeps the existing public function names
# so bot.py can continue importing these functions without changing its flow.
W, H = 2560, 1440

BG = (7, 10, 15)
PANEL = (10, 13, 19)
WHITE = (245, 248, 250)
MUTED = (123, 137, 151)
GREEN = (62, 235, 133)
GREEN_DARK = (16, 105, 66)
RED = (255, 86, 99)
BLUE = (111, 183, 255)


def _font(size, bold=False):
    candidates = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
        if bold else
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def format_num(n):
    try:
        n = int(n or 0)
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
        if n >= 1_000:
            return f"{n / 1_000:.1f}K".replace(".0K", "K")
        return f"{n:,}"
    except Exception:
        return str(n)


def _fit_text(draw, text, max_width, start=74, minimum=34, bold=True):
    size = start
    while size > minimum:
        f = _font(size, bold)
        if draw.textbbox((0, 0), str(text), font=f)[2] <= max_width:
            return f
        size -= 2
    return _font(minimum, bold)


def _rounded_gradient(size, top, bottom, radius=0):
    width, height = size
    layer = Image.new("RGB", size)
    px = layer.load()
    for y in range(height):
        t = y / max(1, height - 1)
        c = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        for x in range(width):
            px[x, y] = c
    if radius:
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1),
                                                radius=radius, fill=255)
        layer.putalpha(mask)
    return layer


def _galaxy_background():
    random.seed(27)
    img = Image.new("RGB", (W, H), BG)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    # Subtle nebula blooms, kept behind the card.
    gd.ellipse((1650, 650, 2950, 1680), fill=(17, 72, 135, 95))
    gd.ellipse((-500, 650, 650, 1600), fill=(12, 102, 65, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(150))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    d = ImageDraw.Draw(img)
    for _ in range(1050):
        x = random.randrange(W)
        y = random.randrange(H)
        r = random.choice((1, 1, 2, 2, 3))
        a = random.randrange(35, 145)
        d.ellipse((x-r, y-r, x+r, y+r), fill=(170, 194, 220, a))
    return img


def _load_avatar(pic_url, size=470):
    if pic_url:
        try:
            response = requests.get(pic_url, timeout=8,
                                    headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
            avatar = Image.open(BytesIO(response.content)).convert("RGB")
            return avatar.resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            pass
    # Neutral fallback avatar; never substitutes another account's photo.
    avatar = Image.new("RGB", (size, size), (34, 49, 58))
    d = ImageDraw.Draw(avatar)
    d.ellipse((size*.31, size*.18, size*.69, size*.56), fill=(120, 143, 151))
    d.rounded_rectangle((size*.19, size*.58, size*.81, size*1.08),
                        radius=int(size*.25), fill=(120, 143, 151))
    return avatar


def _circle_avatar(img, avatar, box, ring_color):
    x1, y1, x2, y2 = box
    diameter = x2 - x1
    avatar = avatar.resize((diameter, diameter), Image.Resampling.LANCZOS)
    mask = Image.new("L", (diameter, diameter), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, diameter-1, diameter-1), fill=255)
    img.paste(avatar, (x1, y1), mask)
    d = ImageDraw.Draw(img)
    d.ellipse((x1-13, y1-13, x2+13, y2+13), outline=(225, 235, 240), width=7)
    d.ellipse((x1-22, y1-22, x2+22, y2+22), outline=ring_color, width=9)


def create_dashboard_card(user_data, pfp_bytes=None):
    # Retains the original dashboard-card interface used by /start.
    img = Image.new("RGB", (1840, 960), (11, 17, 25))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((18, 18, 1822, 942), radius=48,
                        fill=(13, 20, 29), outline=(40, 75, 65), width=5)
    d.rounded_rectangle((42, 42, 620, 918), radius=38, fill=(14, 53, 39))
    d.text((90, 95), "VASUDEV", font=_font(54, True), fill=GREEN)
    d.text((90, 170), "INSTAGRAM MONITOR", font=_font(25, True), fill=(177, 196, 190))
    d.text((90, 330), str(user_data.get("name", "User"))[:24],
           font=_fit_text(d, user_data.get("name", "User"), 480, 54), fill=WHITE)
    d.text((90, 405), "@" + str(user_data.get("username", "user")),
           font=_font(32), fill=(153, 195, 174))
    if pfp_bytes:
        try:
            avatar = Image.open(BytesIO(pfp_bytes)).convert("RGB").resize((240, 240))
            mask = Image.new("L", (240, 240), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, 239, 239), fill=255)
            img.paste(avatar, (185, 555), mask)
            d.ellipse((175, 545, 435, 805), outline=GREEN, width=8)
        except Exception:
            pass
    x0 = 700
    d.text((x0, 100), "ACCOUNT OVERVIEW", font=_font(27, True), fill=MUTED)
    d.text((x0, 175), "Monitoring dashboard", font=_font(66, True), fill=WHITE)
    labels = [
        ("TIME LEFT", user_data.get("time_left", "—")),
        ("BANS", user_data.get("bans", 0)),
        ("UNBANS", user_data.get("unbans", 0)),
        ("WATCHING", user_data.get("watching", 0)),
    ]
    for i, (label, value) in enumerate(labels):
        x = x0 + i * 275
        d.rounded_rectangle((x, 360, x+245, 570), radius=25, fill=(18, 28, 38),
                            outline=(40, 58, 65), width=3)
        d.text((x+24, 400), label, font=_font(21, True), fill=MUTED)
        d.text((x+24, 465), str(value), font=_fit_text(d, value, 200, 42), fill=WHITE)
    d.text((x0, 690), str(user_data.get("footer_left", "Membership")),
           font=_font(29, True), fill=GREEN)
    d.text((x0, 755), str(user_data.get("footer_right", "")),
           font=_font(25), fill=MUTED)
    bio = BytesIO()
    img.save(bio, "PNG", optimize=True)
    bio.seek(0)
    return bio


def create_alert_banner(ig_data, alert_type="UNBAN", requested_by=None, scanned_at=None):
    """
    Build a dynamic account alert card.
    UNBAN = account is live/recovered; BAN = account is unavailable/banned.
    Profile, username and stats always come from this scan's ig_data.
    """
    is_live = str(alert_type).upper() == "UNBAN"
    accent = GREEN if is_live else RED
    status = "ACCOUNT IS LIVE" if is_live else "ACCOUNT UNAVAILABLE"
    username = str(ig_data.get("username") or "unknown").lstrip("@")
    display_name = str(ig_data.get("name") or username)
    requested_by = str(requested_by or "Vasudev Radar").lstrip("@")
    scanned_at = scanned_at or datetime.now().strftime("%d %b %Y · %H:%M:%S IST")

    img = _galaxy_background()
    d = ImageDraw.Draw(img)

    # Main two-panel card, matching the supplied reference composition.
    card = (75, 55, 2485, 1290)
    d.rounded_rectangle(card, radius=58, fill=(9, 12, 17, 255),
                        outline=(48, 63, 76, 255), width=8)
    left = (90, 70, 930, 1275)
    grad = _rounded_gradient((840, 1205), (28, 77, 56), (10, 38, 31), 48)
    img.paste(grad, (90, 70), grad if grad.mode == "RGBA" else None)
    d = ImageDraw.Draw(img)
    d.line((930, 78, 930, 1270), fill=accent, width=5)

    avatar = _load_avatar(ig_data.get("pic_url"))
    _circle_avatar(img, avatar, (270, 285, 750, 765), accent)
    d = ImageDraw.Draw(img)
    pill = "LIVE" if is_live else "DOWN"
    pill_box = (365, 870, 655, 970)
    d.rounded_rectangle(pill_box, radius=30, fill=accent)
    pf = _font(48, True)
    pb = d.textbbox((0, 0), pill, font=pf)
    d.text(((pill_box[0]+pill_box[2]-(pb[2]-pb[0]))/2, 888),
           pill, font=pf, fill=(5, 20, 13) if is_live else WHITE)
    d.text((235, 1080), "VASUDEV  /  RADAR", font=_font(29, True), fill=(190, 220, 205))

    # Right panel header and account information.
    x = 1060
    d.rounded_rectangle((x, 135, x+62, 197), radius=15, fill=accent)
    d.text((x+15, 139), "V", font=_font(43, True), fill=(5, 18, 13))
    d.text((x+90, 147), "VASUDEV", font=_font(33, True), fill=WHITE)
    d.text((x+275, 153), "/  ACCOUNT SCAN", font=_font(25, True), fill=(104, 119, 135))
    d.text((2180, 155), "RADAR", font=_font(24, True), fill=(104, 119, 135))

    d.text((x, 285), status, font=_fit_text(d, status, 1300, 91, 54), fill=WHITE)
    d.rounded_rectangle((x, 405, x+150, 420), radius=7, fill=accent)
    d.text((x, 475), display_name[:36],
           font=_fit_text(d, display_name, 1270, 65, 38), fill=WHITE)
    d.text((x, 565), "@" + username[:40], font=_font(43, True), fill=(151, 206, 177))

    # Three live stats, dynamically populated from the API response.
    d.line((x, 675, 2380, 675), fill=(38, 47, 59), width=3)
    stat_items = [
        ("POSTS", format_num(ig_data.get("posts", 0))),
        ("FOLLOWERS", format_num(ig_data.get("followers", 0))),
        ("FOLLOWING", format_num(ig_data.get("following", 0))),
    ]
    stat_x = [x, x+455, x+910]
    for (label, value), sx in zip(stat_items, stat_x):
        d.text((sx, 730), label, font=_font(25, True), fill=(105, 119, 134))
        d.text((sx, 795), value, font=_font(72, True), fill=WHITE)

    d.line((x, 920, 2380, 920), fill=(38, 47, 59), width=3)
    d.text((x, 980), "REQUESTED BY", font=_font(23, True), fill=(105, 119, 134))
    d.text((x, 1030), "@" + requested_by[:35], font=_font(37, True), fill=WHITE)
    d.text((x, 1160), "SCANNED  " + scanned_at, font=_font(23), fill=(105, 119, 134))
    d.text((2040, 1160), "VASUDEV · RADAR", font=_font(22, True), fill=accent)

    bio = BytesIO()
    # Supersize the final artwork to 4K UHD output for crisp Telegram rendering.
    final_img = img.convert("RGB").resize((3840, 2160), Image.Resampling.LANCZOS)
    final_img.save(bio, "PNG", optimize=True)
    bio.seek(0)
    return bio
