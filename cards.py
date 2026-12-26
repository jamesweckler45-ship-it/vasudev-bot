from datetime import datetime
from io import BytesIO
from PIL import Image, ImageDraw
import requests


def format_num(n):
  try:
    n = int(n)
    if n >= 1_000_000:
      return f"{n/1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
      return f"{n/1_000:.1f}K".replace(".0K", "K")
    return f"{n:,}"
  except:
    return str(n)


def create_dashboard_card(user_data, pfp_bytes=None):
  W, H = 920, 480
  img = Image.new("RGB", (W, H), color=(14, 24, 42))
  draw = ImageDraw.Draw(img)

  draw.rounded_rectangle(
      [15, 15, W - 15, H - 15],
      radius=28,
      fill=(18, 34, 60),
      outline=(45, 90, 150),
      width=3,
  )
  draw.rectangle([15, 365, W - 15, 425], fill=(12, 22, 40))

  draw.text((50, 40), "VASUDEV  ·  INSTAGRAM MONITOR", fill=(130, 175, 230))
  plan_badge = user_data["plan"].upper()
  badge_color = (56, 189, 248) if plan_badge == "FREE TRIAL" else (250, 204, 21)
  if plan_badge in ["EXPIRED", "NONE"]:
    plan_badge = "NO ACTIVE PLAN"
    badge_color = (248, 113, 113)
  draw.text((620, 38), plan_badge, fill=badge_color)

  draw.text((50, 115), user_data["name"][:22], fill=(255, 255, 255))
  draw.text((50, 155), f"@{user_data['username']}", fill=(148, 163, 184))

  uid_str = str(user_data["user_id"]).ljust(10, "0")
  formatted_uid = f"{uid_str[:4]}  {uid_str[4:8]}  {uid_str[8:10]}"
  draw.text((50, 205), formatted_uid, fill=(226, 232, 240))
  draw.text(
      (310, 205), f"JOINED: {user_data['joined']}", fill=(148, 163, 184)
  )

  if pfp_bytes:
    try:
      pfp = Image.open(BytesIO(pfp_bytes)).convert("RGB").resize((145, 145))
      mask = Image.new("L", (145, 145), 0)
      ImageDraw.Draw(mask).ellipse((0, 0, 145, 145), fill=255)
      img.paste(pfp, (710, 105), mask)
      draw.ellipse((706, 101, 859, 254), outline=(56, 189, 248), width=4)
    except:
      pass
  else:
    draw.ellipse((710, 105, 855, 250), fill=(30, 58, 95))

  stats = [
      ("TIME LEFT", user_data["time_left"], (255, 255, 255)),
      ("BANS", str(user_data["bans"]), (248, 113, 113)),
      ("UNBANS", str(user_data["unbans"]), (74, 222, 128)),
      ("WATCHING", str(user_data["watching"]), (56, 189, 248)),
  ]
  x_pos = 50
  for label, val, col in stats:
    draw.text((x_pos, 280), val, fill=col)
    draw.text((x_pos, 315), label, fill=(148, 163, 184))
    x_pos += 175

  draw.text((50, 385), user_data["footer_left"], fill=(203, 213, 225))
  draw.text((640, 385), user_data["footer_right"], fill=(56, 189, 248))
  draw.text(
      (50, 440),
      "Powered by James Khanna  ·  @ubportals",
      fill=(100, 116, 139),
  )

  bio = BytesIO()
  img.save(bio, "PNG")
  bio.seek(0)
  return bio


def create_alert_banner(ig_data, alert_type="UNBAN"):
  W, H = 900, 360
  img = Image.new("RGB", (W, H), color=(10, 10, 12))
  draw = ImageDraw.Draw(img)

  try:
    res = requests.get(ig_data["pic_url"], timeout=6)
    pfp = Image.open(BytesIO(res.content)).convert("RGB").resize((170, 170))
    mask = Image.new("L", (170, 170), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 170, 170), fill=255)
    img.paste(pfp, (75, 95), mask)
    border_col = (34, 197, 94) if alert_type == "UNBAN" else (239, 68, 68)
    draw.ellipse((70, 90, 250, 270), outline=border_col, width=5)
  except:
    draw.ellipse((75, 95, 245, 265), fill=(40, 40, 45))

  draw.text((300, 115), f"@{ig_data['username']}", fill=(255, 255, 255))
  pill_col = (0, 149, 246) if alert_type == "UNBAN" else (220, 38, 38)
  pill_txt = "LIVE" if alert_type == "UNBAN" else "BANNED"
  draw.rounded_rectangle([540, 108, 660, 145], radius=10, fill=pill_col)
  draw.text((572, 118), pill_txt, fill=(255, 255, 255))

  stats_line = (
      f"{format_num(ig_data.get('posts', 0))} posts    "
      f" {format_num(ig_data.get('followers', 0))} followers    "
      f" {format_num(ig_data.get('following', 0))} following"
  )
  draw.text((300, 185), stats_line, fill=(220, 220, 220))
  draw.text((300, 235), ig_data.get("name", ""), fill=(160, 160, 160))

  bio = BytesIO()
  img.save(bio, "PNG")
  bio.seek(0)
  return bio
