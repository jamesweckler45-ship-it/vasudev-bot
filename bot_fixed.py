from io import BytesIO
import os
import json
import time
import threading
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timedelta, timezone
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from cards import create_dashboard_card, create_alert_banner, format_num

try:
    import psycopg2
except ImportError:
    psycopg2 = None

try:
    from pymongo import MongoClient
except ImportError:
    MongoClient = None

# ================= DETAILS CONFIGURED =================
BOT_TOKEN = os.getenv("BOT_TOKEN")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY")
DATABASE_URL = os.getenv("DATABASE_URL")
MONGO_URI = os.getenv("MONGO_URI")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7900512992"))
OWNER_USERNAME = os.getenv("OWNER_USERNAME", "@ubportals")

PLAN_PRESETS = {
    "1d": {"days": 1, "price": "₹20", "label": "1 Day Starter"},
    "7d": {"days": 7, "price": "₹120", "label": "7 Days Weekly"},
    "30d": {"days": 30, "price": "₹299", "label": "30 Days Monthly"},
}

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is missing")

if not RAPIDAPI_KEY:
    raise RuntimeError("RAPIDAPI_KEY environment variable is missing")

IST = timezone(timedelta(hours=5, minutes=30))
# ======================================================


def now_ist():
    return datetime.now(IST)


def now_iso():
    return now_ist().isoformat()


def parse_iso(dt_str):
    if not dt_str:
        return None
    dt = datetime.fromisoformat(dt_str)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt


# --- Render Port Binding Fix ---
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"VASUDEV Monitor Bot is Running!")

    def log_message(self, format, *args):
        pass


def run_web_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), KeepAliveHandler)
    server.serve_forever()


threading.Thread(target=run_web_server, daemon=True).start()
# -------------------------------

bot = telebot.TeleBot(BOT_TOKEN)
DB_FILE = os.getenv("DB_PATH", "database.json")
db_lock = threading.RLock()
user_states = {}

# ================= PERSISTENT DATABASE ENGINE =================
pg_conn = None
mongo_col = None


def init_storage():
    global pg_conn, mongo_col
    if DATABASE_URL and psycopg2:
        try:
            pg_conn = psycopg2.connect(DATABASE_URL)
            pg_conn.autocommit = True
            with pg_conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS bot_state (
                        id INTEGER PRIMARY KEY,
                        data TEXT NOT NULL
                    )
                    """
                )
            print("Storage: Connected to PostgreSQL (Persistent)")
            return
        except Exception as e:
            print("PostgreSQL init failed, falling back:", e)
            pg_conn = None

    if MONGO_URI and MongoClient:
        try:
            client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            mongo_col = client["vasudev_bot"]["state"]
            print("Storage: Connected to MongoDB (Persistent)")
            return
        except Exception as e:
            print("MongoDB init failed, falling back:", e)
            mongo_col = None

    print(f"Storage: Using local JSON file ({DB_FILE})")


init_storage()


def _default_db():
    return {"users": {}, "monitors": []}


def load_db():
    with db_lock:
        data = None
        if DATABASE_URL and psycopg2:
            try:
                global pg_conn
                if pg_conn is None or pg_conn.closed:
                    pg_conn = psycopg2.connect(DATABASE_URL)
                    pg_conn.autocommit = True
                with pg_conn.cursor() as cur:
                    cur.execute("SELECT data FROM bot_state WHERE id = 1")
                    row = cur.fetchone()
                    if row:
                        data = json.loads(row[0])
                    else:
                        data = _default_db()
                        save_db(data)
            except Exception as e:
                print("PostgreSQL load error:", e)

        if data is None and mongo_col is not None:
            try:
                doc = mongo_col.find_one({"_id": "main_state"})
                if doc and "data" in doc:
                    data = doc["data"]
                else:
                    data = _default_db()
                    save_db(data)
            except Exception as e:
                print("MongoDB load error:", e)

        if data is None:
            if not os.path.exists(DB_FILE):
                data = _default_db()
            else:
                try:
                    with open(DB_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = _default_db()

        data.setdefault("users", {})
        data.setdefault("monitors", [])
        return data


def save_db(data):
    with db_lock:
        if DATABASE_URL and psycopg2:
            try:
                global pg_conn
                if pg_conn is None or pg_conn.closed:
                    pg_conn = psycopg2.connect(DATABASE_URL)
                    pg_conn.autocommit = True
                payload = json.dumps(data)
                with pg_conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO bot_state (id, data)
                        VALUES (1, %s)
                        ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data
                        """,
                        (payload,),
                    )
                return
            except Exception as e:
                print("PostgreSQL save error:", e)

        if mongo_col is not None:
            try:
                mongo_col.update_one(
                    {"_id": "main_state"},
                    {"$set": {"data": data}},
                    upsert=True,
                )
                return
            except Exception as e:
                print("MongoDB save error:", e)

        tmp_file = f"{DB_FILE}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_file, DB_FILE)


# ================= USER & PLAN HELPERS =================

def get_user(uid):
    with db_lock:
        db = load_db()
        uid = str(uid)

        if uid not in db["users"]:
            db["users"][uid] = {
                "plan": "none",
                "plan_label": "NONE",
                "trial_used": False,
                "expiry": None,
                "slots": 999999,
                "bans": 0,
                "unbans": 0,
                "joined": now_ist().strftime("%m/%y"),
            }

            if int(uid) == ADMIN_ID:
                db["users"][uid]["plan"] = "admin"
                db["users"][uid]["plan_label"] = "ADMIN"
                db["users"][uid]["slots"] = 999999
                db["users"][uid]["expiry"] = (
                    now_ist() + timedelta(days=3650)
                ).isoformat()

            save_db(db)

        return db["users"][uid]


def is_active(user):
    if not user:
        return False
    if user.get("plan") == "admin":
        return True
    exp = parse_iso(user.get("expiry"))
    if not exp:
        return False
    return now_ist() < exp


def time_left_str(user):
    if user.get("plan") == "admin":
        return "UNLIMITED"
    if not is_active(user):
        return "0h 0m"

    diff = parse_iso(user["expiry"]) - now_ist()
    days = diff.days
    hours = diff.seconds // 3600
    mins = (diff.seconds % 3600) // 60

    if days > 0:
        return f"{days}d {hours}h"
    return f"{hours}h {mins}m"


def format_duration(seconds):
    seconds = max(0, int(seconds))
    d = seconds // 86400
    h = (seconds % 86400) // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{d}d {h}h {m}m {s}s"


def assign_plan_to_user(target_id, days, label=None):
    target_id = str(target_id)
    get_user(target_id)
    plan_tag = label or f"{days}D PREMIUM"

    with db_lock:
        db = load_db()
        current_exp = parse_iso(db["users"][target_id].get("expiry"))
        base_time = current_exp if (current_exp and current_exp > now_ist()) else now_ist()

        db["users"][target_id]["plan"] = "premium"
        db["users"][target_id]["plan_label"] = plan_tag
        db["users"][target_id]["slots"] = 999999
        db["users"][target_id]["expiry"] = (
            base_time + timedelta(days=int(days))
        ).isoformat()
        save_db(db)
        return db["users"][target_id]


# ================= INSTAGRAM SCAN ENGINE =================

def _extract_profile_dict(payload):
    """Recursively finds a user profile dictionary inside varied RapidAPI JSON structures."""
    if not isinstance(payload, dict):
        return None

    candidates = [
        payload.get("user_data"),
        payload.get("data"),
        payload.get("user"),
        payload.get("result"),
        payload,
    ]
    for item in candidates:
        if isinstance(item, dict):
            if isinstance(item.get("user"), dict):
                item = item["user"]
            if item.get("username") or item.get("pk") or item.get("id"):
                return item
    return None


def _safe_int(val):
    try:
        if isinstance(val, dict) and "count" in val:
            return int(val["count"] or 0)
        return int(val or 0)
    except Exception:
        return 0


def _check_via_rapidapi(clean_user):
    api_host = "instagram-scraper-stable-api.p.rapidapi.com"
    api_url = f"https://{api_host}/ig_get_fb_profile_hover.php"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": api_host,
    }

    try:
        response = requests.get(
            api_url,
            headers=headers,
            params={"username_or_url": clean_user},
            timeout=12,
        )

        if response.status_code in (401, 403, 429) or response.status_code >= 500:
            return {
                "status": "SCAN INCONCLUSIVE",
                "exists": None,
                "username": clean_user,
                "reason": f"RapidAPI HTTP {response.status_code}",
            }

        try:
            result = response.json()
        except ValueError:
            return {
                "status": "SCAN INCONCLUSIVE",
                "exists": None,
                "username": clean_user,
                "reason": "RapidAPI non-JSON response",
            }

        if not isinstance(result, dict):
            return {
                "status": "SCAN INCONCLUSIVE",
                "exists": None,
                "username": clean_user,
                "reason": "RapidAPI unexpected format",
            }

        raw_msg = str(
            result.get("message")
            or result.get("error")
            or result.get("detail")
            or ""
        ).lower()

        if any(
            err_word in raw_msg
            for err_word in (
                "rate limit",
                "too many requests",
                "quota",
                "subscribed",
                "unauthorized",
                "forbidden",
                "api key",
                "timeout",
                "timed out",
                "internal server error",
                "bad gateway",
                "service unavailable",
            )
        ):
            return {
                "status": "SCAN INCONCLUSIVE",
                "exists": None,
                "username": clean_user,
                "reason": f"RapidAPI: {raw_msg[:75]}",
            }

        user_data = _extract_profile_dict(result)
        if user_data:
            posts = (
                user_data.get("media_count")
                if user_data.get("media_count") is not None
                else user_data.get("edge_owner_to_timeline_media", 0)
            )
            followers = (
                user_data.get("follower_count")
                if user_data.get("follower_count") is not None
                else user_data.get("edge_followed_by", 0)
            )
            following = (
                user_data.get("following_count")
                if user_data.get("following_count") is not None
                else user_data.get("edge_follow", 0)
            )
            pic_url = (
                user_data.get("profile_pic_url_hd")
                or user_data.get("profile_pic_url")
                or ""
            )
            return {
                "status": "LIVE",
                "exists": True,
                "name": user_data.get("full_name") or user_data.get("username") or clean_user,
                "username": user_data.get("username") or clean_user,
                "posts": _safe_int(posts),
                "followers": _safe_int(followers),
                "following": _safe_int(following),
                "pic_url": pic_url,
            }

        not_found_phrases = (
            "not found",
            "user not found",
            "doesn't exist",
            "does not exist",
            "no user",
            "account suspended",
            "page isn't available",
            "page not found",
            "invalid username",
        )
        if response.status_code == 404 or any(p in raw_msg for p in not_found_phrases):
            return {
                "status": "NOT FOUND",
                "exists": False,
                "username": clean_user,
            }

        if "user_data" in result and result["user_data"] in (None, {}, []):
            return {
                "status": "NOT FOUND",
                "exists": False,
                "username": clean_user,
            }

        print(f"[DEBUG RapidAPI Raw for {clean_user}]:", str(result)[:300])
        return {
            "status": "SCAN INCONCLUSIVE",
            "exists": None,
            "username": clean_user,
            "reason": f"Unrecognized API keys: {list(result.keys())[:4]}",
        }

    except requests.exceptions.Timeout:
        return {
            "status": "SCAN INCONCLUSIVE",
            "exists": None,
            "username": clean_user,
            "reason": "RapidAPI timeout",
        }
    except requests.exceptions.RequestException as e:
        return {
            "status": "SCAN INCONCLUSIVE",
            "exists": None,
            "username": clean_user,
            "reason": f"Network error: {type(e).__name__}",
        }
    except Exception as e:
        return {
            "status": "SCAN INCONCLUSIVE",
            "exists": None,
            "username": clean_user,
            "reason": f"Parser error: {type(e).__name__}",
        }


def _check_via_ig_web_fallback(clean_user):
    """Backup direct Instagram web_profile_info check when primary RapidAPI is inconclusive."""
    url = f"https://www.instagram.com/api/v1/users/web_profile_info/?username={clean_user}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 13; SM-G991B) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
        ),
        "X-IG-App-ID": "936619743392459",
        "Accept": "*/*",
        "Referer": f"https://www.instagram.com/{clean_user}/",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 404:
            return {
                "status": "NOT FOUND",
                "exists": False,
                "username": clean_user,
            }
        if resp.status_code == 200:
            data = resp.json()
            user = (data.get("data") or {}).get("user")
            if isinstance(user, dict) and user.get("username"):
                return {
                    "status": "LIVE",
                    "exists": True,
                    "name": user.get("full_name") or user.get("username") or clean_user,
                    "username": user.get("username") or clean_user,
                    "posts": _safe_int(user.get("edge_owner_to_timeline_media")),
                    "followers": _safe_int(user.get("edge_followed_by")),
                    "following": _safe_int(user.get("edge_follow")),
                    "pic_url": user.get("profile_pic_url_hd") or user.get("profile_pic_url") or "",
                }
            if data.get("status") == "ok" and user is None:
                return {
                    "status": "NOT FOUND",
                    "exists": False,
                    "username": clean_user,
                }
    except Exception:
        pass
    return None


def check_instagram(username):
    clean_user = username.strip().lstrip("@").lower()
    primary = _check_via_rapidapi(clean_user)
    if primary["status"] in ("LIVE", "NOT FOUND"):
        return primary

    fallback = _check_via_ig_web_fallback(clean_user)
    if fallback and fallback["status"] in ("LIVE", "NOT FOUND"):
        return fallback

    return primary


# ================= KEYBOARDS & DASHBOARD =================

def home_keyboard(user):
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("📡 Monitor", callback_data="menu_monitor"))
    kb.row(InlineKeyboardButton("📋 My List", callback_data="menu_list"))
    kb.row(
        InlineKeyboardButton("📊 Status", callback_data="menu_status"),
        InlineKeyboardButton("⚙️ Settings", callback_data="menu_settings"),
    )

    if not user["trial_used"] and user["plan"] == "none":
        kb.row(
            InlineKeyboardButton(
                "⏳ Claim 24h Free Trial",
                callback_data="claim_trial",
            )
        )
    kb.row(
        InlineKeyboardButton(
            "💎 Plans (₹20 / ₹120 / ₹299)",
            callback_data="view_plans",
        )
    )
    kb.row(InlineKeyboardButton("✖️ Close", callback_data="close_msg"))
    return kb


def monitor_keyboard():
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🔓 Unban Monitor", callback_data="add_unban"))
    kb.row(InlineKeyboardButton("🔨 Ban Monitor", callback_data="add_ban"))
    kb.row(
        InlineKeyboardButton("⬅️ Back", callback_data="back_home"),
        InlineKeyboardButton("✖️ Close", callback_data="close_msg"),
    )
    return kb


def plans_keyboard():
    owner_clean = OWNER_USERNAME.replace("@", "")
    tg_base = f"https://t.me/{owner_clean}"
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton(
            "⚡ Buy 1 Day Plan — ₹20",
            url=f"{tg_base}?text=Hi%20I%20want%20to%20buy%201%20Day%20Plan%20(Rs%2020)",
        )
    )
    kb.row(
        InlineKeyboardButton(
            "🔥 Buy 7 Days Plan — ₹120",
            url=f"{tg_base}?text=Hi%20I%20want%20to%20buy%207%20Days%20Plan%20(Rs%20120)",
        )
    )
    kb.row(
        InlineKeyboardButton(
            "👑 Buy 30 Days Plan — ₹299",
            url=f"{tg_base}?text=Hi%20I%20want%20to%20buy%2030%20Days%20Plan%20(Rs%20299)",
        )
    )
    kb.row(InlineKeyboardButton("✖️ Close", callback_data="close_msg"))
    return kb


def send_dashboard(chat_id, tg_user):
    db = load_db()
    u = get_user(tg_user.id)

    my_monitors = [m for m in db["monitors"] if m["user_id"] == tg_user.id]
    unban_cnt = len([m for m in my_monitors if m["type"] == "UNBAN"])
    ban_cnt = len([m for m in my_monitors if m["type"] == "BAN"])

    pfp_bytes = None
    try:
        photos = bot.get_user_profile_photos(tg_user.id, limit=1)
        if photos.total_count > 0:
            file_info = bot.get_file(photos.photos[0][-1].file_id)
            pfp_bytes = bot.download_file(file_info.file_path)
    except Exception as e:
        print("Telegram profile photo error:", e)

    active = is_active(u)
    plan_display = u.get("plan_label") or u["plan"].upper()
    if u["plan"] == "trial":
        plan_display = "FREE TRIAL"

    status_text = (
        f"Running · {plan_display}"
        if active
        else "Stopped · Plan Expired"
    )

    exp_dt = parse_iso(u.get("expiry"))
    exp_str = (
        exp_dt.strftime("until %d %b %Y %H:%M")
        if active and exp_dt
        else f"Contact {OWNER_USERNAME}"
    )

    card_data = {
        "name": tg_user.first_name or "User",
        "username": tg_user.username or "user",
        "user_id": tg_user.id,
        "joined": u["joined"],
        "plan": plan_display,
        "time_left": time_left_str(u),
        "bans": u["bans"],
        "unbans": u["unbans"],
        "watching": len(my_monitors),
        "footer_left": "24h Free Trial" if u["plan"] == "trial" else plan_display,
        "footer_right": exp_str,
    }

    caption = (
        f"❖ **VASUDEV MONITOR**\n"
        f"_Ban & unban alerts · by {OWNER_USERNAME}_\n\n"
        f"{'🟢' if active else '🔴'} **{status_text}**\n"
        f"> UNBAN: `{unban_cnt}`\n"
        f"> BAN: `{ban_cnt}`\n"
        f"> WATCHING: `{len(my_monitors)}` (Unlimited)\n\n"
        f"Tap 📡 **Monitor** to get started."
    )

    try:
        card_img = create_dashboard_card(card_data, pfp_bytes)
        bot.send_photo(
            chat_id,
            card_img,
            caption=caption,
            parse_mode="Markdown",
            reply_markup=home_keyboard(u),
        )
    except Exception as e:
        print("Dashboard card error:", e)
        bot.send_message(
            chat_id,
            caption,
            parse_mode="Markdown",
            reply_markup=home_keyboard(u),
        )


def send_plans_menu(chat_id, user_id):
    u = get_user(user_id)
    plan_display = u.get("plan_label") or u["plan"].upper()

    txt = (
        f"💎 **VASUDEV PREMIUM PLANS**\n\n"
        f"• **Current Plan:** `{plan_display}`\n"
        f"• **Time Left:** `{time_left_str(u)}`\n"
        f"• **Access:** `Unlimited Monitoring`\n\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ **1 Day Plan** — `₹20` *(24h Unlimited)*\n"
        f"🔥 **7 Days Plan** — `₹120` *(7 Days Unlimited)*\n"
        f"👑 **30 Days Plan** — `₹299` *(30 Days Unlimited)*\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Plan buy karne ke liye niche button par click karein ya DM karein: **{OWNER_USERNAME}**\n"
        f"*(Apni User ID `{user_id}` zaroor bhejein)*"
    )
    bot.send_message(
        chat_id,
        txt,
        parse_mode="Markdown",
        reply_markup=plans_keyboard(),
    )


# ================= USER COMMANDS =================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    send_dashboard(message.chat.id, message.from_user)


@bot.message_handler(commands=["trial"])
def cmd_trial(message):
    uid = str(message.from_user.id)
    get_user(uid)

    with db_lock:
        db = load_db()
        if db["users"][uid]["trial_used"]:
            bot.reply_to(
                message,
                "⚠️ **Aap apna 24h Free Trial pehle hi use kar chuke hain!**\n\n"
                f"1 Day (₹20) / 7 Days (₹120) / 30 Days (₹299) plan buy karne ke liye `/premium` dekhein ya contact karein: **{OWNER_USERNAME}**",
                parse_mode="Markdown",
            )
            return

        db["users"][uid]["plan"] = "trial"
        db["users"][uid]["plan_label"] = "FREE TRIAL"
        db["users"][uid]["trial_used"] = True
        db["users"][uid]["slots"] = 999999
        db["users"][uid]["expiry"] = (now_ist() + timedelta(hours=24)).isoformat()
        save_db(db)

    bot.reply_to(
        message,
        "✅ **24-Hour Free Trial Activated!** (Unlimited Monitoring)\n"
        "Ab `/start` bhej kar monitoring shuru karein.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["premium"])
def cmd_premium(message):
    send_plans_menu(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["check"])
def cmd_check(message):
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Use: `/check username`", parse_mode="Markdown")
        return

    raw_arg = parts[1]
    target = raw_arg.strip().lstrip("@").lower()
    if not target or not target.replace(".", "").replace("_", "").isalnum():
        bot.reply_to(message, "❌ Invalid Instagram username.")
        return

    msg = bot.reply_to(message, f"🔍 Scanning `@{target}`...", parse_mode="Markdown")
    data = check_instagram(target)
    status = data["status"]

    if status == "LIVE":
        bot.edit_message_text(
            f"🟢 **STATUS: LIVE — @{data['username']}**\n\n"
            f"• **Name:** {data.get('name', target)}\n"
            f"• **Posts:** `{format_num(data['posts'])}`\n"
            f"• **Followers:** `{format_num(data['followers'])}`\n"
            f"• **Following:** `{format_num(data['following'])}`",
            message.chat.id,
            msg.message_id,
            parse_mode="Markdown",
        )
    elif status == "NOT FOUND":
        bot.edit_message_text(
            f"🔴 **STATUS: NOT FOUND — @{target}**\n\n"
            f"Account does not exist, is suspended, or is currently unavailable.",
            message.chat.id,
            msg.message_id,
            parse_mode="Markdown",
        )
    else:
        reason = data.get("reason", "Temporary API or network error")
        bot.edit_message_text(
            f"🟡 **STATUS: SCAN INCONCLUSIVE — @{target}**\n\n"
            f"Could not verify account status due to an API or network issue.\n"
            f"• **Details:** `{reason}`",
            message.chat.id,
            msg.message_id,
            parse_mode="Markdown",
        )


@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    user_states.pop(message.from_user.id, None)
    bot.reply_to(message, "❌ Current action cancelled.")


# ================= ADMIN COMMANDS =================

@bot.message_handler(commands=["admin"])
def admin_help(message):
    if message.from_user.id != ADMIN_ID:
        return
    txt = (
        "👑 **VASUDEV ADMIN PANEL**\n\n"
        "**Quick Plan Commands (Unlimited Monitoring):**\n"
        "• `/add1d USER_ID` — 1 Day (₹20)\n"
        "• `/add7d USER_ID` — 7 Days (₹120)\n"
        "• `/add30d USER_ID` — 30 Days (₹299)\n"
        "• `/giveplan USER_ID` — Button se plan select karein\n\n"
        "**Custom & Management:**\n"
        "• `/addplan USER_ID DAYS` — Custom days plan\n"
        "• `/removeplan USER_ID`\n"
        "• `/userinfo USER_ID`\n"
        "• `/stats`\n"
        "• `/broadcast MESSAGE`"
    )
    bot.reply_to(message, txt, parse_mode="Markdown")


def _handle_quick_preset(message, preset_key):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()
    preset = PLAN_PRESETS[preset_key]
    cmd_name = parts[0].lstrip("/")

    if len(parts) < 2:
        bot.reply_to(
            message,
            f"Format: `/{cmd_name} USER_ID`",
            parse_mode="Markdown",
        )
        return

    target_id = parts[1].strip()
    if not target_id.isdigit():
        bot.reply_to(message, "❌ Valid numeric `USER_ID` dein.", parse_mode="Markdown")
        return

    days = preset["days"]
    price = preset["price"]
    label = f"{days}D PLAN"
    updated_user = assign_plan_to_user(target_id, days, label=label)

    bot.reply_to(
        message,
        f"✅ **{label} ({price}) Activated!**\n"
        f"• **User ID:** `{target_id}`\n"
        f"• **Duration:** `{days} Day(s)` (Unlimited)\n"
        f"• **Total Left:** `{time_left_str(updated_user)}`",
        parse_mode="Markdown",
    )

    try:
        bot.send_message(
            int(target_id),
            f"🎉 **{label} Activated!**\n"
            f"• Duration: `{days} Day(s)`\n"
            f"• Access: `Unlimited Monitoring`\n"
            f"• Time Left: `{time_left_str(updated_user)}`\n\n"
            f"/start bhej kar dashboard dekhein!",
            parse_mode="Markdown",
        )
    except Exception:
        pass


@bot.message_handler(commands=["add1d"])
def admin_add1d(message):
    _handle_quick_preset(message, "1d")


@bot.message_handler(commands=["add7d"])
def admin_add7d(message):
    _handle_quick_preset(message, "7d")


@bot.message_handler(commands=["add30d"])
def admin_add30d(message):
    _handle_quick_preset(message, "30d")


@bot.message_handler(commands=["giveplan"])
def admin_giveplan(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Format: `/giveplan USER_ID`", parse_mode="Markdown")
        return

    target_id = parts[1].strip()
    if not target_id.isdigit():
        bot.reply_to(message, "Format: `/giveplan USER_ID`", parse_mode="Markdown")
        return

    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("⚡ 1 Day (₹20)", callback_data=f"adm_plan:1d:{target_id}"),
        InlineKeyboardButton("🔥 7 Days (₹120)", callback_data=f"adm_plan:7d:{target_id}"),
    )
    kb.row(
        InlineKeyboardButton("👑 30 Days (₹299)", callback_data=f"adm_plan:30d:{target_id}"),
    )
    kb.row(InlineKeyboardButton("✖️ Cancel", callback_data="close_msg"))

    bot.reply_to(
        message,
        f"👑 Select a plan to assign to User `{target_id}`:",
        parse_mode="Markdown",
        reply_markup=kb,
    )


@bot.message_handler(commands=["addplan"])
def admin_addplan(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()
    if len(parts) < 3:
        bot.reply_to(message, "Format: `/addplan USER_ID DAYS`", parse_mode="Markdown")
        return

    try:
        target_id = parts[1].strip()
        if not target_id.isdigit():
            raise ValueError("Invalid User ID")
        days = int(parts[2])
        if days <= 0:
            raise ValueError("Days must be positive")
    except ValueError:
        bot.reply_to(message, "❌ Invalid values. Use: `/addplan USER_ID DAYS`", parse_mode="Markdown")
        return

    label = f"{days}D PLAN"
    updated_user = assign_plan_to_user(target_id, days, label=label)

    bot.reply_to(
        message,
        f"✅ User `{target_id}` ko **{days} din** ke liye Unlimited Plan de diya gaya!\n"
        f"• **Total Left:** `{time_left_str(updated_user)}`",
        parse_mode="Markdown",
    )

    try:
        bot.send_message(
            int(target_id),
            f"🎉 **Premium Plan Activated!**\n"
            f"• Duration: `{days} Days`\n"
            f"• Access: `Unlimited Monitoring`\n\n"
            f"/start bhej kar dashboard dekhein!",
            parse_mode="Markdown",
        )
    except Exception:
        pass


@bot.message_handler(commands=["removeplan"])
def admin_removeplan(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Format: `/removeplan USER_ID`", parse_mode="Markdown")
        return

    target_id = parts[1].strip()
    with db_lock:
        db = load_db()
        if target_id not in db["users"]:
            bot.reply_to(message, "❌ User database mein nahi mila.")
            return

        db["users"][target_id]["plan"] = "none"
        db["users"][target_id]["plan_label"] = "NONE"
        db["users"][target_id]["slots"] = 0
        db["users"][target_id]["expiry"] = None
        save_db(db)

    bot.reply_to(message, f"🗑️ User `{target_id}` ka plan remove kar diya gaya.", parse_mode="Markdown")


@bot.message_handler(commands=["userinfo"])
def admin_userinfo(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Format: `/userinfo USER_ID`", parse_mode="Markdown")
        return

    target_id = parts[1].strip()
    db = load_db()
    if target_id not in db["users"]:
        bot.reply_to(message, "❌ User database mein nahi mila.")
        return

    u = db["users"][target_id]
    plan_display = u.get("plan_label") or u["plan"].upper()
    active_m = [
        f"@{m['target']} [{m.get('last_status', 'PENDING')}]"
        for m in db["monitors"]
        if str(m["user_id"]) == target_id
    ]

    txt = (
        f"👤 **User Info (`{target_id}`)**\n\n"
        f"• **Plan:** {plan_display}\n"
        f"• **Time Left:** {time_left_str(u)}\n"
        f"• **Active Monitors:** `{len(active_m)}` (Unlimited)\n"
        f"• **Trial Used:** {u['trial_used']}\n"
        f"• **Watching:** {', '.join(active_m) if active_m else 'None'}"
    )
    bot.reply_to(message, txt, parse_mode="Markdown")


@bot.message_handler(commands=["stats"])
def admin_stats(message):
    if message.from_user.id != ADMIN_ID:
        return

    db = load_db()
    total_users = len(db["users"])
    active_paid = len([
        u for u in db["users"].values()
        if u["plan"] == "premium" and is_active(u)
    ])
    total_monitors = len(db["monitors"])

    txt = (
        f"📊 **VASUDEV BOT STATS**\n\n"
        f"• **Total Users:** `{total_users}`\n"
        f"• **Active Premium Users:** `{active_paid}`\n"
        f"• **Active Monitors Running:** `{total_monitors}`"
    )
    bot.reply_to(message, txt, parse_mode="Markdown")


@bot.message_handler(commands=["broadcast"])
def admin_broadcast(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split(" ", 1)
    if len(parts) < 2:
        bot.reply_to(message, "Format: `/broadcast Your message here`", parse_mode="Markdown")
        return

    msg_text = parts[1]
    db = load_db()
    sent, failed = 0, 0

    for uid in list(db["users"].keys()):
        try:
            bot.send_message(
                int(uid),
                f"📢 **ANNOUNCEMENT**\n\n{msg_text}",
                parse_mode="Markdown",
            )
            sent += 1
            time.sleep(0.1)
        except Exception:
            failed += 1

    bot.reply_to(
        message,
        f"✅ Broadcast complete!\n• Sent: `{sent}`\n• Failed: `{failed}`",
        parse_mode="Markdown",
    )


# ================= CALLBACK HANDLER =================

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    uid = call.from_user.id
    u = get_user(uid)
    db = load_db()

    if call.data.startswith("adm_plan:"):
        if uid != ADMIN_ID:
            bot.answer_callback_query(call.id, "Unauthorized", show_alert=True)
            return

        _, preset_key, target_id = call.data.split(":", 2)
        preset = PLAN_PRESETS.get(preset_key)
        if not preset:
            return

        days = preset["days"]
        price = preset["price"]
        label = f"{days}D PLAN"
        updated_user = assign_plan_to_user(target_id, days, label=label)

        bot.answer_callback_query(call.id, f"✅ {label} Assigned!")
        bot.edit_message_text(
            f"✅ **{label} ({price}) Activated!**\n"
            f"• **User ID:** `{target_id}`\n"
            f"• **Duration:** `{days} Day(s)` (Unlimited)\n"
            f"• **Time Left:** `{time_left_str(updated_user)}`",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="Markdown",
        )

        try:
            bot.send_message(
                int(target_id),
                f"🎉 **{label} Activated!**\n"
                f"• Duration: `{days} Day(s)`\n"
                f"• Access: `Unlimited Monitoring`\n"
                f"• Time Left: `{time_left_str(updated_user)}`\n\n"
                f"/start bhej kar dashboard dekhein!",
                parse_mode="Markdown",
            )
        except Exception:
            pass
        return

    if call.data == "close_msg":
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data == "view_plans":
        bot.answer_callback_query(call.id)
        send_plans_menu(call.message.chat.id, uid)
        return

    if call.data == "claim_trial":
        if u["trial_used"]:
            bot.answer_callback_query(
                call.id,
                f"Trial already used! Contact {OWNER_USERNAME}",
                show_alert=True,
            )
            return

        with db_lock:
            db = load_db()
            db["users"][str(uid)]["plan"] = "trial"
            db["users"][str(uid)]["plan_label"] = "FREE TRIAL"
            db["users"][str(uid)]["trial_used"] = True
            db["users"][str(uid)]["slots"] = 999999
            db["users"][str(uid)]["expiry"] = (now_ist() + timedelta(hours=24)).isoformat()
            save_db(db)

        bot.answer_callback_query(call.id, "✅ 24h Free Trial Activated!")
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        send_dashboard(call.message.chat.id, call.from_user)
        return

    if call.data == "menu_monitor":
        if not is_active(u):
            bot.answer_callback_query(
                call.id,
                f"❌ Plan Expired! Contact {OWNER_USERNAME} to buy plan (₹20 / ₹120 / ₹299).",
                show_alert=True,
            )
            return

        my_monitors = [m for m in db["monitors"] if m["user_id"] == uid]
        unban_cnt = len([m for m in my_monitors if m["type"] == "UNBAN"])
        ban_cnt = len([m for m in my_monitors if m["type"] == "BAN"])

        cap = (
            f"📡 **MONITOR**\n"
            f"_Choose what you want to watch._\n\n"
            f"🟢 **Running**\n"
            f"> UNBAN: `{unban_cnt}`\n"
            f"> BAN: `{ban_cnt}`\n\n"
            f"> 🔓 **Unban Monitor**\n"
            f"> Alerts you when a banned account comes back.\n\n"
            f"> 🔨 **Ban Monitor**\n"
            f"> Alerts you when a live account gets banned."
        )

        try:
            bot.edit_message_caption(
                cap,
                call.message.chat.id,
                call.message.message_id,
                parse_mode="Markdown",
                reply_markup=monitor_keyboard(),
            )
        except Exception:
            bot.send_message(
                call.message.chat.id,
                cap,
                parse_mode="Markdown",
                reply_markup=monitor_keyboard(),
            )

    elif call.data in ["add_unban", "add_ban"]:
        if not is_active(u):
            bot.answer_callback_query(
                call.id,
                f"❌ Plan Expired! Contact {OWNER_USERNAME}",
                show_alert=True,
            )
            return

        m_type = "UNBAN" if call.data == "add_unban" else "BAN"
        user_states[uid] = m_type

        bot.send_message(
            call.message.chat.id,
            f"✍️ Send the Instagram **username** to start **{m_type} MONITOR** (or `/cancel`):",
            parse_mode="Markdown",
        )

    elif call.data == "menu_list":
        my_monitors = [m for m in db["monitors"] if m["user_id"] == uid]
        if not my_monitors:
            bot.answer_callback_query(
                call.id,
                "📋 Your watchlist is empty!",
                show_alert=True,
            )
            return

        txt = "📋 **Your Active Monitors:**\n\n"
        for idx, m in enumerate(my_monitors, 1):
            icon = "🔓" if m["type"] == "UNBAN" else "🔨"
            st = m.get("last_status") or "PENDING"
            txt += f"{idx}. {icon} `@{m['target']}` ({m['type']} · `{st}`)\n"

        txt += "\nTo remove any user, send `/remove username`"
        bot.send_message(call.message.chat.id, txt, parse_mode="Markdown")

    elif call.data == "menu_status":
        plan_display = u.get("plan_label") or u["plan"].upper()
        my_monitors = [m for m in db["monitors"] if m["user_id"] == uid]
        bot.answer_callback_query(
            call.id,
            f"Plan: {plan_display} | Left: {time_left_str(u)} | Watching: {len(my_monitors)} (Unlimited)",
            show_alert=True,
        )

    elif call.data == "menu_settings":
        bot.answer_callback_query(
            call.id,
            f"VASUDEV MONITOR · Owner: {OWNER_USERNAME}",
            show_alert=True,
        )

    elif call.data == "back_home":
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        send_dashboard(call.message.chat.id, call.from_user)


# ================= REMOVE MONITOR =================

@bot.message_handler(commands=["remove"])
def cmd_remove(message):
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Use: `/remove username`", parse_mode="Markdown")
        return

    target = parts[1].strip().lstrip("@").lower()
    with db_lock:
        db = load_db()
        before = len(db["monitors"])
        db["monitors"] = [
            m for m in db["monitors"]
            if not (m["user_id"] == message.from_user.id and m["target"] == target)
        ]
        removed = len(db["monitors"]) < before
        if removed:
            save_db(db)

    if removed:
        bot.reply_to(message, f"🗑️ Removed `@{target}` from your list.", parse_mode="Markdown")
    else:
        bot.reply_to(message, f"⚠️ `@{target}` was not found in your active monitors.", parse_mode="Markdown")


# ================= USERNAME INPUT (INSTANT BASELINE SCAN) =================

@bot.message_handler(
    func=lambda m: (
        m.from_user is not None
        and m.from_user.id in user_states
        and (not m.text or not m.text.startswith("/"))
    )
)
def handle_username_input(message):
    uid = message.from_user.id
    m_type = user_states.pop(uid)

    if not message.text:
        bot.reply_to(message, "❌ Please send a valid Instagram username.")
        return

    target = message.text.strip().lstrip("@").lower()
    if not target or not target.replace(".", "").replace("_", "").isalnum():
        bot.reply_to(message, "❌ Invalid username. Please send a valid Instagram username.")
        return

    u = get_user(uid)
    if not is_active(u):
        bot.reply_to(message, f"❌ Plan Expired! Contact {OWNER_USERNAME} to renew.")
        return

    db = load_db()
    my_monitors = [m for m in db["monitors"] if m["user_id"] == uid]

    if any(m["target"] == target for m in my_monitors):
        bot.reply_to(
            message,
            f"⚠️ `@{target}` is already in your monitor list.",
            parse_mode="Markdown",
        )
        return

    wait_msg = bot.reply_to(
        message,
        f"🔍 Running initial scan for `@{target}`...",
        parse_mode="Markdown",
    )

    ig = check_instagram(target)
    scan_time = now_iso()
    initial_status = ig["status"]

    baseline_status = initial_status if initial_status in ("LIVE", "NOT FOUND") else None

    monitor_entry = {
        "user_id": uid,
        "username": message.from_user.username or "user",
        "target": target,
        "type": m_type,
        "added_at": scan_time,
        "last_status": baseline_status,
        "state_since": scan_time if baseline_status else None,
        "last_checked": scan_time,
        "cached_profile": {
            "username": ig.get("username", target),
            "name": ig.get("name", target),
            "posts": ig.get("posts", 0),
            "followers": ig.get("followers", 0),
            "following": ig.get("following", 0),
            "pic_url": ig.get("pic_url", ""),
        },
    }

    with db_lock:
        db = load_db()
        db["monitors"].append(monitor_entry)
        save_db(db)
        new_count = len([m for m in db["monitors"] if m["user_id"] == uid])

    if initial_status == "LIVE":
        status_block = (
            f"🟢 **Initial Status:** `LIVE`\n"
            f"• **Name:** {ig.get('name', target)}\n"
            f"• **Posts:** `{format_num(ig['posts'])}` | "
            f"**Followers:** `{format_num(ig['followers'])}` | "
            f"**Following:** `{format_num(ig['following'])}`\n"
        )
    elif initial_status == "NOT FOUND":
        status_block = (
            f"🔴 **Initial Status:** `NOT FOUND`\n"
            f"• **Profile:** `@{target}` (Currently unavailable/suspended)\n"
        )
    else:
        reason = ig.get("reason", "Temporary API or network error")
        status_block = (
            f"🟡 **Initial Status:** `SCAN INCONCLUSIVE`\n"
            f"• **Reason:** `{reason}`\n"
            f"• Baseline will lock automatically on the next successful scan.\n"
        )

    plan_display = u.get("plan_label") or u["plan"].upper()
    reply_text = (
        f"✅ **Added `@{target}` to {m_type} MONITOR**\n\n"
        f"{status_block}"
        f"• **Monitor Type:** `{m_type}`\n"
        f"• **Total Watching:** `{new_count}` ({plan_display} · Unlimited)\n\n"
        f"_Continuous monitoring active (checks every 45s). Alerts trigger only on status change._"
    )

    bot.edit_message_text(
        reply_text,
        message.chat.id,
        wait_msg.message_id,
        parse_mode="Markdown",
    )


# ================= ALERT SENDER HELPER =================

def dispatch_transition_alert(m, ig, alert_type, duration_seconds):
    now_dt = now_ist()
    now_str = now_dt.strftime("%Y-%m-%d %I:%M %p IST")
    scanned_at_card = now_dt.strftime("%d %b %Y · %H:%M:%S IST")
    taken = format_duration(duration_seconds)
    requester = m.get("username") or "user"
    cached = m.get("cached_profile") or {}

    if alert_type == "UNBAN":
        card_payload = {
            "username": ig.get("username", m["target"]),
            "name": ig.get("name", cached.get("name", m["target"])),
            "posts": ig.get("posts", cached.get("posts", 0)),
            "followers": ig.get("followers", cached.get("followers", 0)),
            "following": ig.get("following", cached.get("following", 0)),
            "pic_url": ig.get("pic_url") or cached.get("pic_url", ""),
        }
        caption = (
            f"🟢 **UNBAN ALERT | Account Recovered — @{card_payload['username']} 🏆✅**\n\n"
            f"• **Status:** `LIVE`\n"
            f"• **Posts:** `{format_num(card_payload['posts'])}` | "
            f"**Followers:** `{format_num(card_payload['followers'])}` | "
            f"**Following:** `{format_num(card_payload['following'])}`\n"
            f"• **Time Taken:** `{taken}`\n"
            f"• **Detected At:** `{now_str}`\n"
            f"• **Requested By:** `@{requester}`"
        )
    else:
        card_payload = {
            "username": m["target"],
            "name": cached.get("name", m["target"]),
            "posts": cached.get("posts", 0),
            "followers": cached.get("followers", 0),
            "following": cached.get("following", 0),
            "pic_url": cached.get("pic_url", ""),
        }
        caption = (
            f"🔴 **BAN ALERT | Account Unavailable — @{m['target']} 🔨🚫**\n\n"
            f"• **Status:** `NOT FOUND`\n"
            f"• **Last Known Stats:** `{format_num(card_payload['posts'])}` Posts | "
            f"`{format_num(card_payload['followers'])}` Followers | "
            f"`{format_num(card_payload['following'])}` Following\n"
            f"• **Time Taken:** `{taken}`\n"
            f"• **Detected At:** `{now_str}`\n"
            f"• **Requested By:** `@{requester}`"
        )

    try:
        banner = create_alert_banner(
            card_payload,
            alert_type,
            requested_by=requester,
            scanned_at=scanned_at_card,
        )
        bot.send_photo(
            m["user_id"],
            banner,
            caption=caption,
            parse_mode="Markdown",
        )
    except Exception as e:
        print(f"Alert card generation/send failed for @{m['target']}, sending text fallback:", e)
        bot.send_message(
            m["user_id"],
            caption,
            parse_mode="Markdown",
        )


# ================= CONTINUOUS MONITORING WORKER =================


def dispatch_transition_alert(m, ig, alert_type, duration_seconds):
    now_dt = now_ist()
    now_str = now_dt.strftime("%Y-%m-%d %I:%M %p")
    scanned_at_card = now_dt.strftime("%d %b %Y · %H:%M:%S IST")
    taken = format_duration(duration_seconds)
    requester = m.get("username") or "user"
    cached = m.get("cached_profile") or {}

    if alert_type == "UNBAN":
        username = (
            ig.get("username")
            or cached.get("username")
            or m["target"]
        )
        posts = ig.get("posts", cached.get("posts", 0))
        followers = ig.get("followers", cached.get("followers", 0))
        following = ig.get("following", cached.get("following", 0))
        pic_url = ig.get("pic_url") or cached.get("pic_url", "")

        caption = (
            f"Account Recovered | @{username} 🏆✅\n\n"
            f"Taken Time: {taken}\n"
            f"Time: {now_str}\n"
            f"By: @{requester}\n"
            f"{format_num(followers)} Followers "
            f"{format_num(following)} Following "
            f"{format_num(posts)} Posts"
        )

        if pic_url:
            try:
                response = requests.get(
                    pic_url,
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=12,
                )
                response.raise_for_status()

                photo = BytesIO(response.content)
                photo.name = "instagram_profile.jpg"

                bot.send_photo(
                    m["user_id"],
                    photo,
                    caption=caption,
                )
                return

            except Exception as e:
                print(
                    f"Instagram PFP fetch/send failed for @{username}:",
                    e,
                )

        bot.send_message(
            m["user_id"],
            caption + "\n\n(Profile photo unavailable.)",
        )
        return

    else:
        card_payload = {
            "username": m["target"],
            "name": cached.get("name", m["target"]),
            "posts": cached.get("posts", 0),
            "followers": cached.get("followers", 0),
            "following": cached.get("following", 0),
            "pic_url": cached.get("pic_url", ""),
        }
        caption = (
            f"🔴 **BAN ALERT | Account Unavailable — @{m['target']} 🔨🚫**\n\n"
            f"• **Status:** `NOT FOUND`\n"
            f"• **Last Known Stats:** `{format_num(card_payload['posts'])}` Posts | "
            f"`{format_num(card_payload['followers'])}` Followers | "
            f"`{format_num(card_payload['following'])}` Following\n"
            f"• **Time Taken:** `{taken}`\n"
            f"• **Detected At:** `{now_dt.strftime('%Y-%m-%d %I:%M %p IST')}`\n"
            f"• **Requested By:** `@{requester}`"
        )

    try:
        banner = create_alert_banner(
            card_payload,
            alert_type,
            requested_by=requester,
            scanned_at=scanned_at_card,
        )
        bot.send_photo(
            m["user_id"],
            banner,
            caption=caption,
            parse_mode="Markdown",
        )
    except Exception as e:
        print(
            f"Alert card generation/send failed for @{m['target']}, sending text fallback:",
            e,
        )
        bot.send_message(
            m["user_id"],
            caption,
            parse_mode="Markdown",
        )

                    dispatch_transition_alert(m, ig, alert_to_send, duration_sec)

                time.sleep(1.5)

        except Exception as e:
            print("Worker Error:", e)

        time.sleep(45)


# ================= START BOT =================

threading.Thread(target=radar_worker, daemon=True).start()
print("VASUDEV Bot by James Khanna (@ubportals) is LIVE!")

bot.delete_webhook(drop_pending_updates=True)
time.sleep(2)
bot.infinity_polling(skip_pending=True)
