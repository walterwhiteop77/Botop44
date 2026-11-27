"""Admin panel – manage workers, admins, groups and settings from inside the bot."""
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery
from pymongo.errors import DuplicateKeyError
from . import db, utils, keyboards as kb
from .handlers_private import STATE, CI

NUM_KEYS = {"auto_on_minutes": (0, 1440), "daily_limit": (1, 100),
            "session_minutes": (1, 1440), "warn_limit": (1, 20)}
LABELS = {"auto_on_minutes": "Auto-ON minutes after OFF (0 = never)", "daily_limit": "Daily toggle limit per worker",
          "session_minutes": "Login session minutes", "warn_limit": "Warns before ban",
          "welcome_text": "Welcome text ({mention}, {chat} allowed)"}


async def panel_text():
    s = await db.get_settings()
    nw = await db.workers.count_documents({})
    ng = await db.groups.count_documents({})
    return (f"🛡 <b>Admin panel</b>\n\nWorkers: {nw} • Groups: {ng}\n"
            f"⏱ Auto-ON after: {s['auto_on_minutes']} min\n🔢 Daily limit: {s['daily_limit']}\n"
            f"⌛ Session: {s['session_minutes']} min\n⚠️ Warn limit: {s['warn_limit']}\n"
            f"👋 Welcome: {'ON' if s['welcome_enabled'] else 'OFF'}")


async def add_worker(login_id, secret, name, by):
    try:
        login_id = login_id.strip()
        if await db.workers.find_one({"login_id": login_id}, collation=CI):
            return False
        await db.workers.insert_one({"login_id": login_id, "secret_hash": db.hash_secret(secret),
                                     "name": name or login_id, "active": True, "created_at": db.now(),
                                     "created_by": by})
        await db.log("worker_add", by, login_id)
        return True
    except DuplicateKeyError:
        return False


async def admin_step(client, m: Message, st):
    uid = m.from_user.id
    if not await utils.is_admin(uid):
        STATE.pop(uid, None)
        return
    step = st["step"]
    if step.startswith("ub_"):
        from . import userbot
        return await userbot.step(client, m, st)
    if step == "a_addw":
        parts = m.text.split(maxsplit=2)
        try:
            await m.delete()
        except Exception:
            pass
        if len(parts) < 2:
            STATE.pop(uid, None)
            return await m.reply("Format: <code>login_id secret [name]</code>")
        STATE.pop(uid, None)
        ok = await add_worker(parts[0], parts[1], parts[2] if len(parts) > 2 else "", uid)
        return await m.reply(f"✅ Worker <code>{parts[0]}</code> added." if ok else "❌ That Login ID already exists.",
                             reply_markup=kb.back_admin())
    if step.startswith("a_set:"):
        key = step.split(":", 1)[1]
        STATE.pop(uid, None)
        if key in NUM_KEYS:
            lo, hi = NUM_KEYS[key]
            if not m.text.strip().isdigit() or not lo <= int(m.text) <= hi:
                return await m.reply(f"❌ Send a number between {lo} and {hi}.", reply_markup=kb.back_admin())
            val = int(m.text)
        else:
            val = m.text
        await db.set_setting(key, val)
        await db.log("setting", uid, extra={key: val})
        return await m.reply(f"✅ {LABELS[key]} set to: {val}", reply_markup=kb.back_admin())
    if step == "a_addadmin":
        STATE.pop(uid, None)
        if not m.text.strip().lstrip("-").isdigit():
            return await m.reply("❌ Send a numeric user ID.", reply_markup=kb.back_admin())
        await db.admins.update_one({"user_id": int(m.text)}, {"$set": {"user_id": int(m.text)}}, upsert=True)
        return await m.reply("✅ Admin added.", reply_markup=kb.back_admin())


def register(app: Client):
    admin_only = filters.create(lambda _, __, u: True)  # real check inside (async)

    async def guard(uid):
        return await utils.is_admin(uid)

    @app.on_message(filters.private & filters.command("admin"))
    async def admin(_, m: Message):
        if not await guard(m.from_user.id):
            return await m.reply("⛔ Admins only.")
        await m.reply(await panel_text(), reply_markup=kb.admin_kb())

    @app.on_message(filters.private & filters.command("addworker"))
    async def addworker(_, m: Message):
        if not await guard(m.from_user.id):
            return
        try:
            await m.delete()
        except Exception:
            pass
        if len(m.command) < 3:
            return await m.reply("Usage: /addworker login_id secret [name]")
        ok = await add_worker(m.command[1], m.command[2], " ".join(m.command[3:]), m.from_user.id)
        await m.reply("✅ Added." if ok else "❌ Login ID exists.")

    @app.on_message(filters.private & filters.command("delworker"))
    async def delworker(_, m: Message):
        if not await guard(m.from_user.id) or len(m.command) < 2:
            return
        r = await db.workers.delete_one({"login_id": m.command[1]})
        await db.sessions.delete_many({"login_id": m.command[1]})
        await m.reply("🗑 Deleted." if r.deleted_count else "Not found.")

    @app.on_message(filters.private & filters.command("bindworker"))
    async def bind(_, m: Message):
        """/bindworker login_id tg_user_id  – worker can only log in from that Telegram account"""
        if not await guard(m.from_user.id) or len(m.command) < 3:
            return await m.reply("Usage: /bindworker login_id tg_user_id")
        await db.workers.update_one({"login_id": m.command[1]}, {"$set": {"tg_id": int(m.command[2])}})
        await m.reply("🔗 Bound.")

    @app.on_message(filters.private & filters.command("workers"))
    async def list_workers(_, m: Message):
        if not await guard(m.from_user.id):
            return
        lines = []
        async for w in db.workers.find():
            used = await utils.used_today(w["login_id"])
            lines.append(f"• <code>{w['login_id']}</code> {w.get('name','')} {'✅' if w.get('active') else '⛔'} used {used}")
        await m.reply("\n".join(lines) or "No workers.")

    @app.on_message(filters.private & filters.command(["addadmin", "deladmin"]))
    async def admins_cmd(_, m: Message):
        from .config import OWNER_IDS
        if m.from_user.id not in OWNER_IDS or len(m.command) < 2:
            return await m.reply("Only the owner can manage admins. Usage: /addadmin user_id")
        uid = int(m.command[1])
        if m.command[0] == "addadmin":
            await db.admins.update_one({"user_id": uid}, {"$set": {"user_id": uid}}, upsert=True)
        else:
            await db.admins.delete_one({"user_id": uid})
        await m.reply("✅ Done.")

    @app.on_callback_query(filters.regex(r"^a:"))
    async def cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await guard(uid):
            return await q.answer("Admins only", show_alert=True)
        data = q.data[2:]
        if data == "home":
            STATE.pop(uid, None)
            return await q.message.edit_text(await panel_text(), reply_markup=kb.admin_kb())
        if data == "addw":
            STATE[uid] = {"step": "a_addw"}
            return await q.message.edit_text("Send: <code>login_id secret [name]</code>\n/cancel to stop.")
        if data.startswith("set:"):
            key = data[4:]
            STATE[uid] = {"step": f"a_set:{key}"}
            cur = (await db.get_settings())[key]
            return await q.message.edit_text(f"✏️ {LABELS[key]}\nCurrent: <code>{cur}</code>\n\nSend new value. /cancel to stop.")
        if data == "welcome_toggle":
            s = await db.get_settings()
            await db.set_setting("welcome_enabled", not s["welcome_enabled"])
            return await q.message.edit_text(await panel_text(), reply_markup=kb.admin_kb())
        if data == "resetusage":
            await db.usage.delete_many({"day": db.today()})
            return await q.answer("Today's usage reset for all workers.", show_alert=True)
        if data == "workers":
            from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
            rows = []
            async for w in db.workers.find():
                used = await utils.used_today(w["login_id"])
                rows.append([B(f"{'✅' if w.get('active') else '⛔'} {w['login_id']} ({used} today)",
                               callback_data=f"a:w:{w['login_id']}")])
            rows.append([B("⬅️ Back", callback_data="a:home")])
            return await q.message.edit_text("👷 Workers (tap to manage):", reply_markup=M(rows))
        if data.startswith("w:"):
            from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
            lid = data[2:]
            w = await db.workers.find_one({"login_id": lid})
            if not w:
                return await q.answer("Not found")
            return await q.message.edit_text(
                f"👷 <code>{lid}</code> — {w.get('name')}\nActive: {w.get('active')}\nBound TG ID: {w.get('tg_id','-')}",
                reply_markup=M([[B("⛔ Disable" if w.get("active") else "✅ Enable", callback_data=f"a:wt:{lid}")],
                                [B("🔁 Reset today", callback_data=f"a:wr:{lid}"), B("🗑 Delete", callback_data=f"a:wd:{lid}")],
                                [B("⬅️ Back", callback_data="a:workers")]]))
        if data.startswith(("wt:", "wr:", "wd:")):
            op, lid = data[:2], data[3:]
            if op == "wt":
                w = await db.workers.find_one({"login_id": lid})
                await db.workers.update_one({"login_id": lid}, {"$set": {"active": not w.get("active")}})
                await db.sessions.delete_many({"login_id": lid})
            elif op == "wr":
                await db.usage.delete_one({"login_id": lid, "day": db.today()})
            else:
                await db.workers.delete_one({"login_id": lid})
                await db.sessions.delete_many({"login_id": lid})
            await db.log(f"worker_{op}", uid, lid)
            await q.answer("Done")
            return await q.message.edit_text(await panel_text(), reply_markup=kb.admin_kb())
        if data == "groups":
            lines = []
            async for g in db.groups.find():
                lines.append(f"• {g.get('title')} <code>{g['chat_id']}</code> — {'🟢' if g.get('protected') else '🔴'}")
            return await q.message.edit_text("👥 Groups:\n" + ("\n".join(lines) or "None. Send /register in a group."),
                                             reply_markup=kb.back_admin())
        if data == "logs":
            lines = []
            async for l in db.logs.find().sort("at", -1).limit(15):
                lines.append(f"{l['at']:%m-%d %H:%M} {l['action']} {l.get('login_id') or ''} {l.get('chat_id') or ''}")
            return await q.message.edit_text("📜 Last logs (UTC):\n<code>" + ("\n".join(lines) or "empty") + "</code>",
                                             reply_markup=kb.back_admin())
        if data == "admins":
            ids = [str(a["user_id"]) async for a in db.admins.find()]
            STATE[uid] = {"step": "a_addadmin"}
            return await q.message.edit_text("🛡 Admins: " + (", ".join(ids) or "only owners") +
                                             "\n\nSend a user ID to add as admin, or /cancel.", reply_markup=kb.back_admin())
