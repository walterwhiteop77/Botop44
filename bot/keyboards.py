from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B


def verify_kb():
    return M([[B("🔐 Verify", callback_data="verify")],
              [B("ℹ️ Help", callback_data="help")]])


def worker_home(groups, left, limit):
    rows = []
    for g in groups:
        state = "🟢 ON" if g.get("protected") else "🔴 OFF"
        rows.append([B(f"{g.get('title', g['chat_id'])} — {state}", callback_data=f"g:{g['chat_id']}")])
    rows.append([B(f"📊 Toggles left today: {left}/{limit}", callback_data="noop")])
    rows.append([B("🔄 Refresh", callback_data="home"), B("🚪 Logout", callback_data="logout")])
    return M(rows)


def group_kb(chat_id, protected):
    return M([
        [B("🟢 Turn ON restriction", callback_data=f"on:{chat_id}")] if not protected else
        [B("🔴 Turn OFF restriction", callback_data=f"off:{chat_id}")],
        [B("⬅️ Back", callback_data="home")],
    ])


def admin_kb():
    return M([
        [B("👷 Workers", callback_data="a:workers"), B("➕ Add worker", callback_data="a:addw")],
        [B("👥 Groups", callback_data="a:groups"), B("📜 Logs", callback_data="a:logs")],
        [B("⏱ Auto-ON time", callback_data="a:set:auto_on_minutes"),
         B("🔢 Daily limit", callback_data="a:set:daily_limit")],
        [B("⌛ Session time", callback_data="a:set:session_minutes"),
         B("⚠️ Warn limit", callback_data="a:set:warn_limit")],
        [B("👋 Welcome text", callback_data="a:set:welcome_text"),
         B("👋 Welcome on/off", callback_data="a:welcome_toggle")],
        [B("🤖 Helper account (userbot)", callback_data="ub:home")],
        [B("🛡 Admins", callback_data="a:admins"), B("🧹 Reset today's usage", callback_data="a:resetusage")],
    ])


def back_admin():
    return M([[B("⬅️ Admin panel", callback_data="a:home")]])
