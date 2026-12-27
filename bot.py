
import os
import json
import time
import threading
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timedelta
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from cards import create_dashboard_card, create_alert_banner, format_num

# ================= DETAILS CONFIGURED =================
BOT_TOKEN = os.getenv("BOT_TOKEN")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY")
ADMIN_ID = 7900512992
OWNER_USERNAME = "@ubportals"

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is missing")

if not RAPIDAPI_KEY:
    raise RuntimeError("RAPIDAPI_KEY environment variable is missing")
# ======================================================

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

bot = telebot.TeleBot(BOT_TOKEN)
DB_FILE = "database.json"
user_states = {}


def load_db():
    if not os.path.exists(DB_FILE):
        return {"users": {}, "monitors": []}

    with open(DB_FILE, "r") as f:
        data = json.load(f)

    data.setdefault("users", {})
    data.setdefault("monitors", [])
    return data


def save_db(data):
    with open(DB_FILE, "w") as f:
        json.dump(data, f, indent=2)


def get_user(uid):
    db = load_db()
    uid = str(uid)

    if uid not in db["users"]:
        db["users"][uid] = {
            "plan": "none",
            "trial_used": False,
            "expiry": None,
            "slots": 0,
            "bans": 0,
            "unbans": 0,
            "joined": datetime.now().strftime("%m/%y"),
        }

        if int(uid) == ADMIN_ID:
            db["users"][uid]["plan"] = "admin"
            db["users"][uid]["slots"] = 100
            db["users"][uid]["expiry"] = (
                datetime.now() + timedelta(days=3650)
            ).isoformat()

        save_db(db)

    return db["users"][uid]


def is_active(user):
    if user["plan"] == "admin":
        return True

    if not user["expiry"]:
        return False

    return datetime.now() < datetime.fromisoformat(user["expiry"])


def time_left_str(user):
    if user["plan"] == "admin":
        return "UNLIMITED"

    if not is_active(user):
        return "0h 0m"

    diff = datetime.fromisoformat(user["expiry"]) - datetime.now()
    days = diff.days
    hours = diff.seconds // 3600
    mins = (diff.seconds % 3600) // 60

    if days > 0:
        return f"{days}d {hours}h"

    return f"{hours}h {mins}m"


def format_duration(seconds):
    seconds = int(seconds)
    d = seconds // 86400
    h = (seconds % 86400) // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{d}d {h}h {m}m {s}s"


def check_instagram(username):
    url = (
        "https://instagram-scraper-stable-api.p.rapidapi.com/"
        "ig_get_fb_profile_hover.php"
    )

    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": "instagram-scraper-stable-api.p.rapidapi.com",
    }

    try:
        response = requests.get(
            url,
            headers=headers,
            params={"username_or_url": username},
            timeout=10,
        )
        response.raise_for_status()
        result = response.json()

        user_data = (
            result.get("user_data")
            or result.get("data")
            or result
        )

        if isinstance(user_data, dict) and (
            user_data.get("username") or user_data.get("pk")
        ):
            return {
                "exists": True,
                "name": user_data.get("full_name", username),
                "username": user_data.get("username", username),
                "posts": user_data.get("media_count", 0),
                "followers": user_data.get("follower_count", 0),
                "following": user_data.get("following_count", 0),
                "pic_url": user_data.get("profile_pic_url", ""),
            }

    except Exception as e:
        print("API Error:", e)

    return {"exists": False, "username": username}


def home_keyboard(user):
    kb = InlineKeyboardMarkup()

    kb.row(
        InlineKeyboardButton(
            "📡 Monitor",
            callback_data="menu_monitor",
        )
    )

    kb.row(
        InlineKeyboardButton(
            "📋 My List",
            callback_data="menu_list",
        )
    )

    kb.row(
        InlineKeyboardButton(
            "📊 Status",
            callback_data="menu_status",
        ),
        InlineKeyboardButton(
            "⚙️ Settings",
            callback_data="menu_settings",
        ),
    )

    if not user["trial_used"] and user["plan"] == "none":
        kb.row(
            InlineKeyboardButton(
                "⏳ Claim 24h Free Trial",
                callback_data="claim_trial",
            )
        )
    else:
        kb.row(
            InlineKeyboardButton(
                "💎 Buy Premium Plan",
                url=f"https://t.me/{OWNER_USERNAME.replace('@', '')}",
            )
        )

    kb.row(
        InlineKeyboardButton(
            "✖️ Close",
            callback_data="close_msg",
        )
    )

    return kb


def monitor_keyboard():
    kb = InlineKeyboardMarkup()

    kb.row(
        InlineKeyboardButton(
            "🔓 Unban Monitor",
            callback_data="add_unban",
        )
    )

    kb.row(
        InlineKeyboardButton(
            "🔨 Ban Monitor",
            callback_data="add_ban",
        )
    )

    kb.row(
        InlineKeyboardButton(
            "⬅️ Back",
            callback_data="back_home",
        ),
        InlineKeyboardButton(
            "✖️ Close",
            callback_data="close_msg",
        ),
    )

    return kb


def send_dashboard(chat_id, tg_user):
    db = load_db()
    u = get_user(tg_user.id)

    my_monitors = [
        m for m in db["monitors"]
        if m["user_id"] == tg_user.id
    ]

    unban_cnt = len([
        m for m in my_monitors
        if m["type"] == "UNBAN"
    ])

    ban_cnt = len([
        m for m in my_monitors
        if m["type"] == "BAN"
    ])

    pfp_bytes = None

    try:
        photos = bot.get_user_profile_photos(
            tg_user.id,
            limit=1,
        )

        if photos.total_count > 0:
            file_info = bot.get_file(
                photos.photos[0][-1].file_id
            )
            pfp_bytes = bot.download_file(file_info.file_path)

    except Exception as e:
        print("Telegram profile photo error:", e)

    active = is_active(u)

    status_text = (
        "Running · " + u["plan"].upper()
        if active
        else "Stopped · Plan Expired"
    )

    exp_str = (
        datetime.fromisoformat(u["expiry"]).strftime(
            "until %d %b %Y %H:%M"
        )
        if active and u["expiry"]
        else "Contact @ubportals"
    )

    card_data = {
        "name": tg_user.first_name or "User",
        "username": tg_user.username or "user",
        "user_id": tg_user.id,
        "joined": u["joined"],
        "plan": "FREE TRIAL" if u["plan"] == "trial" else u["plan"],
        "time_left": time_left_str(u),
        "bans": u["bans"],
        "unbans": u["unbans"],
        "watching": len(my_monitors),
        "footer_left": (
            "24h Free Trial"
            if u["plan"] == "trial"
            else "Membership"
        ),
        "footer_right": exp_str,
    }

    card_img = create_dashboard_card(card_data, pfp_bytes)

    caption = (
        f"❖ **VASUDEV MONITOR**\n"
        f"_Ban & unban alerts · by {OWNER_USERNAME}_\n\n"
        f"{'🟢' if active else '🔴'} **{status_text}**\n"
        f"> UNBAN: `{unban_cnt}`\n"
        f"> BAN: `{ban_cnt}`\n"
        f"> SLOTS: `{len(my_monitors)} / {u['slots']}`\n\n"
        f"Tap 📡 **Monitor** to get started."
    )

    bot.send_photo(
        chat_id,
        card_img,
        caption=caption,
        parse_mode="Markdown",
        reply_markup=home_keyboard(u),
    )


# ================= USER COMMANDS =================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    send_dashboard(message.chat.id, message.from_user)


@bot.message_handler(commands=["trial"])
def cmd_trial(message):
    db = load_db()
    uid = str(message.from_user.id)
    get_user(uid)

    db = load_db()

    if db["users"][uid]["trial_used"]:
        bot.reply_to(
            message,
            "⚠️ **Aap apna 24h Free Trial pehle hi use kar chuke hain!**\n\n"
            f"Premium plan buy karne ke liye contact karein: "
            f"**{OWNER_USERNAME}**",
            parse_mode="Markdown",
        )
        return

    db["users"][uid]["plan"] = "trial"
    db["users"][uid]["trial_used"] = True
    db["users"][uid]["slots"] = 2
    db["users"][uid]["expiry"] = (
        datetime.now() + timedelta(hours=24)
    ).isoformat()

    save_db(db)

    bot.reply_to(
        message,
        "✅ **24-Hour Free Trial Activated!** (2 Slots)\n"
        "Ab `/start` bhej kar monitoring shuru karein.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["premium"])
def cmd_premium(message):
    u = get_user(message.from_user.id)

    bot.reply_to(
        message,
        f"💎 **Your Plan Details**\n\n"
        f"• **Plan:** {u['plan'].upper()}\n"
        f"• **Time Left:** {time_left_str(u)}\n"
        f"• **Slots:** {u['slots']}\n\n"
        f"Plan upgrade ya buy karne ke liye DM karein: "
        f"**{OWNER_USERNAME}**",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["check"])
def cmd_check(message):
    parts = message.text.split()

    if len(parts) < 2:
        bot.reply_to(
            message,
            "Use: `/check username`",
            parse_mode="Markdown",
        )
        return

    target = parts[1].replace("@", "").lower()

    msg = bot.reply_to(
        message,
        f"🔍 Checking `@{target}`...",
        parse_mode="Markdown",
    )

    data = check_instagram(target)

    if data["exists"]:
        bot.edit_message_text(
            f"🟢 **Account is LIVE — @{data['username']}**\n\n"
            f"• Posts: `{format_num(data['posts'])}`\n"
            f"• Followers: `{format_num(data['followers'])}`\n"
            f"• Following: `{format_num(data['following'])}`",
            message.chat.id,
            msg.message_id,
            parse_mode="Markdown",
        )
    else:
        bot.edit_message_text(
            f"🔴 **Account Not Found / Banned — @{target}**",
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
        "• `/addplan USER_ID DAYS SLOTS`\n"
        "• `/removeplan USER_ID`\n"
        "• `/userinfo USER_ID`\n"
        "• `/stats`\n"
        "• `/broadcast MESSAGE`"
    )

    bot.reply_to(message, txt, parse_mode="Markdown")


@bot.message_handler(commands=["addplan"])
def admin_addplan(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()

    if len(parts) < 4:
        bot.reply_to(
            message,
            "Format: `/addplan USER_ID DAYS SLOTS`",
            parse_mode="Markdown",
        )
        return

    try:
        target_id = parts[1]
        days = int(parts[2])
        slots = int(parts[3])

        if days <= 0 or slots <= 0:
            raise ValueError("Days and slots must be positive")

    except ValueError:
        bot.reply_to(
            message,
            "❌ Invalid values. Use: `/addplan USER_ID DAYS SLOTS`",
            parse_mode="Markdown",
        )
        return

    get_user(target_id)
    db = load_db()

    db["users"][target_id]["plan"] = "premium"
    db["users"][target_id]["slots"] = slots
    db["users"][target_id]["expiry"] = (
        datetime.now() + timedelta(days=days)
    ).isoformat()

    save_db(db)

    bot.reply_to(
        message,
        f"✅ User `{target_id}` ko **{days} din** ke liye "
        f"**{slots} slots** ka Premium Plan de diya gaya!",
        parse_mode="Markdown",
    )

    try:
        bot.send_message(
            int(target_id),
            f"🎉 **Premium Plan Activated!**\n"
            f"• Duration: `{days} Days`\n"
            f"• Slots: `{slots}`\n\n"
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
        bot.reply_to(
            message,
            "Format: `/removeplan USER_ID`",
            parse_mode="Markdown",
        )
        return

    target_id = parts[1]
    db = load_db()

    if target_id not in db["users"]:
        bot.reply_to(message, "❌ User database mein nahi mila.")
        return

    db["users"][target_id]["plan"] = "none"
    db["users"][target_id]["slots"] = 0
    db["users"][target_id]["expiry"] = None

    save_db(db)

    bot.reply_to(
        message,
        f"🗑️ User `{target_id}` ka plan remove kar diya gaya.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["userinfo"])
def admin_userinfo(message):
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split()

    if len(parts) < 2:
        bot.reply_to(
            message,
            "Format: `/userinfo USER_ID`",
            parse_mode="Markdown",
        )
        return

    target_id = parts[1]
    db = load_db()

    if target_id not in db["users"]:
        bot.reply_to(message, "❌ User database mein nahi mila.")
        return

    u = db["users"][target_id]

    active_m = [
        m["target"]
        for m in db["monitors"]
        if str(m["user_id"]) == target_id
    ]

    txt = (
        f"👤 **User Info (`{target_id}`)**\n\n"
        f"• **Plan:** {u['plan'].upper()}\n"
        f"• **Time Left:** {time_left_str(u)}\n"
        f"• **Slots:** {len(active_m)} / {u['slots']}\n"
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
        bot.reply_to(
            message,
            "Format: `/broadcast Your message here`",
            parse_mode="Markdown",
        )
        return

    msg_text = parts[1]
    db = load_db()

    sent, failed = 0, 0

    for uid in db["users"].keys():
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
        f"✅ Broadcast complete!\n"
        f"• Sent: `{sent}`\n"
        f"• Failed: `{failed}`",
        parse_mode="Markdown",
    )


# ================= CALLBACK HANDLER =================

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    uid = call.from_user.id
    u = get_user(uid)
    db = load_db()

    if call.data == "close_msg":
        bot.delete_message(
            call.message.chat.id,
            call.message.message_id,
        )
        return

    if call.data == "claim_trial":
        if u["trial_used"]:
            bot.answer_callback_query(
                call.id,
                "Trial already used! Contact @ubportals",
                show_alert=True,
            )
            return

        db["users"][str(uid)]["plan"] = "trial"
        db["users"][str(uid)]["trial_used"] = True
        db["users"][str(uid)]["slots"] = 2
        db["users"][str(uid)]["expiry"] = (
            datetime.now() + timedelta(hours=24)
        ).isoformat()

        save_db(db)

        bot.answer_callback_query(
            call.id,
            "✅ 24h Free Trial Activated!",
        )

        bot.delete_message(
            call.message.chat.id,
            call.message.message_id,
        )

        send_dashboard(
            call.message.chat.id,
            call.from_user,
        )
        return

    if call.data == "menu_monitor":
        if not is_active(u):
            bot.answer_callback_query(
                call.id,
                "❌ Plan Expired! Contact @ubportals to buy plan.",
                show_alert=True,
            )
            return

        my_monitors = [
            m for m in db["monitors"]
            if m["user_id"] == uid
        ]

        unban_cnt = len([
            m for m in my_monitors
            if m["type"] == "UNBAN"
        ])

        ban_cnt = len([
            m for m in my_monitors
            if m["type"] == "BAN"
        ])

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

        bot.edit_message_caption(
            cap,
            call.message.chat.id,
            call.message.message_id,
            parse_mode="Markdown",
            reply_markup=monitor_keyboard(),
        )

    elif call.data in ["add_unban", "add_ban"]:
        if not is_active(u):
            bot.answer_callback_query(
                call.id,
                "❌ Plan Expired! Contact @ubportals",
                show_alert=True,
            )
            return

        my_monitors = [
            m for m in db["monitors"]
            if m["user_id"] == uid
        ]

        if len(my_monitors) >= u["slots"]:
            bot.answer_callback_query(
                call.id,
                f"⚠️ Slot limit full ({u['slots']}/{u['slots']})! "
                f"Upgrade via @ubportals",
                show_alert=True,
            )
            return

        m_type = (
            "UNBAN"
            if call.data == "add_unban"
            else "BAN"
        )

        user_states[uid] = m_type

        bot.send_message(
            call.message.chat.id,
            f"✍️ Send the Instagram **username** to start "
            f"**{m_type} MONITOR** (or `/cancel`):",
            parse_mode="Markdown",
        )

    elif call.data == "menu_list":
        my_monitors = [
            m for m in db["monitors"]
            if m["user_id"] == uid
        ]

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
            txt += (
                f"{idx}. {icon} `@{m['target']}` "
                f"({m['type']})\n"
            )

        txt += "\nTo remove any user, send `/remove username`"

        bot.send_message(
            call.message.chat.id,
            txt,
            parse_mode="Markdown",
        )

    elif call.data == "menu_status":
        bot.answer_callback_query(
            call.id,
            f"Plan: {u['plan'].upper()} | Left: {time_left_str(u)}",
            show_alert=True,
        )

    elif call.data == "menu_settings":
        bot.answer_callback_query(
            call.id,
            f"VASUDEV MONITOR · Owner: {OWNER_USERNAME}",
            show_alert=True,
        )

    elif call.data == "back_home":
        bot.delete_message(
            call.message.chat.id,
            call.message.message_id,
        )
        send_dashboard(
            call.message.chat.id,
            call.from_user,
        )


# ================= REMOVE MONITOR =================

@bot.message_handler(commands=["remove"])
def cmd_remove(message):
    parts = message.text.split()

    if len(parts) < 2:
        return

    target = parts[1].replace("@", "").lower()
    db = load_db()

    db["monitors"] = [
        m for m in db["monitors"]
        if not (
            m["user_id"] == message.from_user.id
            and m["target"] == target
        )
    ]

    save_db(db)

    bot.reply_to(
        message,
        f"🗑️ Removed `@{target}` from your list.",
        parse_mode="Markdown",
    )


# ================= USERNAME INPUT =================

@bot.message_handler(
    func=lambda m: (
        m.from_user is not None
        and m.from_user.id in user_states
    )
)
def handle_username_input(message):
    uid = message.from_user.id
    m_type = user_states.pop(uid)

    if not message.text:
        bot.reply_to(
            message,
            "❌ Please send a valid Instagram username.",
        )
        return

    target = message.text.strip().replace("@", "").lower()

    if not target or not target.replace(".", "").replace("_", "").isalnum():
        bot.reply_to(
            message,
            "❌ Invalid username. Please send a valid Instagram username.",
        )
        return

    db = load_db()
    u = get_user(uid)

    my_monitors = [
        m for m in db["monitors"]
        if m["user_id"] == uid
    ]

    if any(m["target"] == target for m in my_monitors):
        bot.reply_to(
            message,
            f"⚠️ `@{target}` is already in your monitor list.",
            parse_mode="Markdown",
        )
        return

    if len(my_monitors) >= u["slots"]:
        bot.reply_to(
            message,
            "⚠️ Your monitor slots are full.",
        )
        return

    db["monitors"].append({
        "user_id": uid,
        "username": message.from_user.username or "user",
        "target": target,
        "type": m_type,
        "added_at": datetime.now().isoformat(),
    })

    save_db(db)

    bot.reply_to(
        message,
        f"**{m_type} MONITOR**\n"
        f"> ✅ Added `@{target}`\n\n"
        f"Your monitored: `{len(my_monitors) + 1}/{u['slots']}` "
        f"({u['plan'].upper()})",
        parse_mode="Markdown",
    )


# ================= MONITORING WORKER =================

def radar_worker():
    while True:
        try:
            db = load_db()
            updated = False
            remaining_monitors = []

            for m in db["monitors"]:
                uid = str(m["user_id"])
                u = db["users"].get(uid)

                if not u or not is_active(u):
                    remaining_monitors.append(m)
                    continue

                ig = check_instagram(m["target"])

                taken = format_duration(
                    (
                        datetime.now()
                        - datetime.fromisoformat(m["added_at"])
                    ).total_seconds()
                )

                now_str = datetime.now().strftime(
                    "%Y-%m-%d %I:%M %p"
                )

                if m["type"] == "UNBAN" and ig["exists"]:
                    banner = create_alert_banner(
                        ig,
                        "UNBAN",
                        requested_by=m.get("username", "user"),
                        scanned_at=datetime.now().strftime(
                            "%d %b %Y · %H:%M:%S IST"
                        ),
                    )

                    cap = (
                        f"**Account Recovered | "
                        f"@{ig['username']} 🏆✅**\n\n"
                        f"`Taken Time: {taken}`\n"
                        f"`Time: {now_str}`\n"
                        f"`By: @{m['username']}`\n"
                        f"`{format_num(ig['followers'])} Followers "
                        f"{format_num(ig['following'])} Following "
                        f"{format_num(ig['posts'])} Posts`"
                    )

                    bot.send_photo(
                        m["user_id"],
                        banner,
                        caption=cap,
                        parse_mode="Markdown",
                    )

                    db["users"][uid]["unbans"] += 1
                    updated = True

                elif m["type"] == "BAN" and not ig["exists"]:
                    banner = create_alert_banner(
                        {
                            "username": m["target"],
                            "name": m["target"],
                        },
                        "BAN",
                        requested_by=m.get("username", "user"),
                        scanned_at=datetime.now().strftime(
                            "%d %b %Y · %H:%M:%S IST"
                        ),
                    )

                    cap = (
                        f"**Account Banned / Down | "
                        f"@{m['target']} 🔨🚫**\n\n"
                        f"`Taken Time: {taken}`\n"
                        f"`Time: {now_str}`\n"
                        f"`By: @{m['username']}`"
                    )

                    bot.send_photo(
                        m["user_id"],
                        banner,
                        caption=cap,
                        parse_mode="Markdown",
                    )

                    db["users"][uid]["bans"] += 1
                    updated = True

                else:
                    remaining_monitors.append(m)

            if updated:
                db["monitors"] = remaining_monitors
                save_db(db)

        except Exception as e:
            print("Worker Error:", e)

        time.sleep(45)


# ================= START BOT =================

threading.Thread(
    target=radar_worker,
    daemon=True,
).start()

print("VASUDEV Bot by James Khanna (@ubportals) is LIVE!")

bot.delete_webhook(drop_pending_updates=True)
time.sleep(2)
bot.infinity_polling(skip_pending=True)
