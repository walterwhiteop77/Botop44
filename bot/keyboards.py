from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
from .utils import clip


def verify_kb():
    return M([
        [B("💎 Buy Subscription", callback_data="pay:start"), B("📋 My Subscription", callback_data="pay:my")],
        [B("💬 Talk with Admin", callback_data="sup:start"), B("ℹ️ Help", callback_data="help")],
        [B("🔐 Worker Verify", callback_data="verify")],
    ])


def cancel_kb(cb: str = "cancel"):
    return M([[B("❎ Cancel", callback_data=cb)]])


def help_kb(logged_in: bool = False):
    if logged_in:
        return M([[B("⬅️ Back", callback_data="home")]])
    return verify_kb()


def worker_home(groups, left: int, limit: int):
    rows = []
    for g in groups:
        state = "🟢 ON" if g.get("protected") else "🔴 OFF"
        title = clip(g.get("title") or g["chat_id"], 28)
        rows.append([B(f"{title} — {state}", callback_data=f"g:{g['chat_id']}")])
    rows.append([B(f"📊 Unlocks left today: {left}/{limit}", callback_data="noop")])
    rows.append([B("🔄 Refresh", callback_data="home"), B("ℹ️ Help", callback_data="help")])
    rows.append([B("🚪 Logout", callback_data="logout")])
    return M(rows)


def group_kb(chat_id: int, protected: bool):
    toggle_btn = (
        B("🔴 Turn OFF restriction", callback_data=f"off:{chat_id}")
        if protected
        else B("🟢 Turn ON restriction", callback_data=f"on:{chat_id}")
    )
    return M([
        [toggle_btn],
        [B("🔄 Refresh", callback_data=f"g:{chat_id}"), B("⬅️ Back", callback_data="home")],
    ])


def admin_kb():
    return M([
        [B("👷 Workers", callback_data="a:workers"), B("➕ Add worker", callback_data="a:addw")],
        [B("👥 Groups", callback_data="a:groups"), B("📜 Logs", callback_data="a:logs")],
        [B("💳 Payments & Subs", callback_data="p:home"), B("💰 Set Prices", callback_data="p:pricing")],
        [B("📚 MBBS Years & Demo", callback_data="p:courses"), B("📝 Texts & Links", callback_data="a:content")],
        [B("💬 Live Support", callback_data="supadm:home"), B("🤖 Helper account", callback_data="ub:home")],
        [B("⏱ Auto-ON time", callback_data="a:set:auto_on_minutes"),
         B("🔢 Daily limit", callback_data="a:set:daily_limit")],
        [B("⌛ Session time", callback_data="a:set:session_minutes"),
         B("⚠️ Warn limit", callback_data="a:set:warn_limit")],
        [B("👋 Welcome text", callback_data="a:set:welcome_text"),
         B("👋 Welcome on/off", callback_data="a:welcome_toggle")],
        [B("🛡 Admins", callback_data="a:admins"), B("🧹 Reset today's usage", callback_data="a:resetusage")],
    ])


def back_admin(cancel: bool = False):
    label = "❎ Cancel" if cancel else "⬅️ Admin panel"
    return M([[B(label, callback_data="a:home")]])


def admin_workers_kb(items):
    rows = []
    for w, used in items:
        lid = w["login_id"]
        icon = "✅" if w.get("active") else "⛔"
        rows.append([B(f"{icon} {clip(lid, 22)} ({used} today)", callback_data=f"a:w:{lid}")])
    rows.append([B("➕ Add worker", callback_data="a:addw"), B("🔄 Refresh", callback_data="a:workers")])
    rows.append([B("⬅️ Admin panel", callback_data="a:home")])
    return M(rows)


def admin_worker_detail_kb(w: dict):
    lid = w["login_id"]
    active = bool(w.get("active"))
    bind_btn = (
        B("🔓 Unbind TG ID", callback_data=f"a:wub:{lid}")
        if w.get("tg_id")
        else B("🔗 Bind TG ID", callback_data=f"a:wb:{lid}")
    )
    return M([
        [B("⛔ Disable" if active else "✅ Enable", callback_data=f"a:wt:{lid}"),
         B("🔁 Reset today", callback_data=f"a:wr:{lid}")],
        [bind_btn, B("🔑 New secret", callback_data=f"a:wp:{lid}")],
        [B("🗑 Delete worker", callback_data=f"a:wd:{lid}")],
        [B("⬅️ Workers", callback_data="a:workers")],
    ])


def admin_groups_kb(groups):
    rows = []
    for g in groups:
        state = "🟢 ON" if g.get("protected") else "🔴 OFF"
        title = clip(g.get("title") or g["chat_id"], 28)
        rows.append([B(f"{title} — {state}", callback_data=f"a:g:{g['chat_id']}")])
    rows.append([B("🔄 Refresh", callback_data="a:groups"), B("⬅️ Admin panel", callback_data="a:home")])
    return M(rows)


def admin_group_detail_kb(g: dict):
    cid = g["chat_id"]
    protected = bool(g.get("protected"))
    toggle_btn = (
        B("🔴 Turn OFF restriction", callback_data=f"a:goff:{cid}")
        if protected
        else B("🟢 Turn ON restriction", callback_data=f"a:gon:{cid}")
    )
    return M([
        [toggle_btn],
        [B("👮 Promote helper", callback_data=f"a:gprom:{cid}"), B("🔄 Sync status", callback_data=f"a:g:{cid}")],
        [B("🗑 Remove group", callback_data=f"a:gdel:{cid}")],
        [B("⬅️ Groups", callback_data="a:groups")],
    ])


def admin_admins_kb(admin_ids: list[int], can_manage: bool):
    rows = []
    if can_manage:
        for aid in admin_ids:
            rows.append([B(f"🗑 Remove admin {aid}", callback_data=f"a:deladmin:{aid}")])
    rows.append([B("⬅️ Admin panel", callback_data="a:home")])
    return M(rows)


def admin_logs_kb():
    return M([
        [B("🔄 Refresh", callback_data="a:logs"), B("⬅️ Admin panel", callback_data="a:home")],
    ])
