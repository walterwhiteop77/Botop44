"""Private chat: worker login flow + protection controls."""
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery
from datetime import timedelta
from . import db, utils, protect, keyboards as kb

class _State(dict):
    """Conversation state kept in memory AND MongoDB, so a restart/sleep (Render/Koyeb) doesn't lose a login."""
    async def load(self):
        async for d in db.db.states.find():
            dict.__setitem__(self, d["_id"], d["s"])

    def _save(self, k):
        import asyncio
        v = dict.get(self, k)
        coro = db.db.states.replace_one({"_id": k}, {"_id": k, "s": v}, upsert=True) if v is not None \
            else db.db.states.delete_one({"_id": k})
        asyncio.get_event_loop().create_task(coro)

    def __setitem__(self, k, v):
        dict.__setitem__(self, k, v); self._save(k)

    def pop(self, k, *a):
        r = dict.pop(self, k, *a); self._save(k); return r

    def update_step(self, k, **kw):
        self[k] = {**dict.get(self, k, {}), **kw}


STATE = _State()
CI = {"locale": "en", "strength": 2}  # case-insensitive Login ID match

NOT_AUTH = ("⛔ <b>You are not an authorised worker.</b>\n\n"
            "If you are authorised, tap <b>Verify</b> below and log in with your Login ID and Secret Key.")


async def worker_home_text(user_id):
    s = await utils.get_session(user_id)
    st = await db.get_settings()
    used = await utils.used_today(s["login_id"])
    groups = [g async for g in db.groups.find({"active": {"$ne": False}})]
    left = max(st["daily_limit"] - used, 0)
    text = (f"✅ Logged in as <code>{s['login_id']}</code>\n"
            f"Session expires in {utils.fmt_left(s['expires_at'])}\n"
            f"Auto-ON after: {st['auto_on_minutes']} min • Daily limit: {st['daily_limit']}\n\n"
            + ("Choose a group:" if groups else "No groups yet. Add me to a group as admin and send /register there."))
    return text, kb.worker_home(groups, left, st["daily_limit"])


def register(app: Client):

    @app.on_message(filters.private & filters.command("start"))
    async def start(_, m: Message):
        STATE.pop(m.from_user.id, None)
        if await utils.get_session(m.from_user.id):
            t, k = await worker_home_text(m.from_user.id)
            return await m.reply(t, reply_markup=k)
        extra = "\n\n🛡 You are an admin — use /admin." if await utils.is_admin(m.from_user.id) else ""
        await m.reply(f"👋 Hi {m.from_user.mention}!\n\n{NOT_AUTH}{extra}", reply_markup=kb.verify_kb())

    @app.on_message(filters.private & filters.command(["cancel"]))
    async def cancel(_, m: Message):
        STATE.pop(m.from_user.id, None)
        await m.reply("❎ Cancelled.")

    @app.on_message(filters.private & filters.command("logout"))
    async def logout_cmd(_, m: Message):
        await db.sessions.delete_one({"user_id": m.from_user.id})
        await m.reply("🚪 Logged out.", reply_markup=kb.verify_kb())

    @app.on_message(filters.private & filters.command("help"))
    async def help_cmd(_, m: Message):
        await m.reply(HELP)

    @app.on_callback_query(filters.regex("^help$"))
    async def help_cb(_, q: CallbackQuery):
        await q.message.edit_text(HELP, reply_markup=kb.verify_kb())

    @app.on_callback_query(filters.regex("^noop$"))
    async def noop(_, q: CallbackQuery):
        await q.answer()

    @app.on_callback_query(filters.regex("^verify$"))
    async def verify(_, q: CallbackQuery):
        uid = q.from_user.id
        a = await db.attempts.find_one({"user_id": uid})
        if a and a.get("locked_until") and a["locked_until"].replace(tzinfo=db.now().tzinfo) > db.now():
            return await q.answer(f"Too many failed attempts. Try again in {utils.fmt_left(a['locked_until'])}.", show_alert=True)
        STATE[uid] = {"step": "login_id"}
        await q.message.edit_text("🆔 Send your <b>unique Login ID</b>.\n\n/cancel to stop.")

    @app.on_callback_query(filters.regex("^logout$"))
    async def logout(_, q: CallbackQuery):
        await db.sessions.delete_one({"user_id": q.from_user.id})
        await q.message.edit_text("🚪 Logged out.\n\n" + NOT_AUTH, reply_markup=kb.verify_kb())

    @app.on_callback_query(filters.regex("^home$"))
    async def home(_, q: CallbackQuery):
        if not await utils.get_session(q.from_user.id):
            return await q.message.edit_text("⌛ Session expired.\n\n" + NOT_AUTH, reply_markup=kb.verify_kb())
        t, k = await worker_home_text(q.from_user.id)
        await q.message.edit_text(t, reply_markup=k)

    @app.on_callback_query(filters.regex(r"^g:(-?\d+)$"))
    async def group_view(_, q: CallbackQuery):
        if not await utils.get_session(q.from_user.id):
            return await q.message.edit_text("⌛ Session expired.\n\n" + NOT_AUTH, reply_markup=kb.verify_kb())
        cid = int(q.matches[0].group(1))
        g = await db.groups.find_one({"chat_id": cid})
        if not g:
            return await q.answer("Group not found", show_alert=True)
        state = "🟢 ON" if g.get("protected") else "🔴 OFF"
        extra = f"\nAuto-ON in: {utils.fmt_left(g.get('on_at'))}" if not g.get("protected") and g.get("on_at") else ""
        await q.message.edit_text(f"👥 <b>{g.get('title')}</b>\nRestrict saving content: {state}{extra}",
                                  reply_markup=kb.group_kb(cid, g.get("protected")))

    @app.on_callback_query(filters.regex(r"^(on|off):(-?\d+)$"))
    async def toggle(_, q: CallbackQuery):
        s = await utils.get_session(q.from_user.id)
        if not s:
            return await q.message.edit_text("⌛ Session expired.\n\n" + NOT_AUTH, reply_markup=kb.verify_kb())
        action, cid = q.matches[0].group(1), int(q.matches[0].group(2))
        st = await db.get_settings()
        used = await utils.used_today(s["login_id"])
        if used >= st["daily_limit"]:
            return await q.answer(f"❌ Daily limit reached ({st['daily_limit']}/day). Try tomorrow.", show_alert=True)
        await q.answer("Working…")
        if action == "on":
            ok, res = await protect.turn_on(cid, q.from_user.id, s["login_id"])
            msg = ("🟢 Restriction ON." if ok
                   else f"❌ Failed: {res}\nMake sure the bot is admin with 'Change group info' right.")
        else:
            ok, res = await protect.turn_off(cid, q.from_user.id, s["login_id"])
            msg = f"🔴 Restriction OFF. It turns back ON automatically in {st['auto_on_minutes']} min." if ok else f"❌ Failed: {res}"
        if ok:
            await utils.add_usage(s["login_id"])
            left = st["daily_limit"] - used - 1
            msg += f"\nToggles left today: {left}"
        g = await db.groups.find_one({"chat_id": cid})
        await q.message.edit_text(msg, reply_markup=kb.group_kb(cid, g.get("protected") if g else False))

    # ---------- text steps (login + admin inputs) ----------
    @app.on_message(filters.private & filters.text & ~filters.regex(r"^/"), group=1)
    async def steps(client, m: Message):
        uid = m.from_user.id
        st = STATE.get(uid)
        if not st:
            return
        step = st["step"]
        if step == "login_id":
            STATE.update_step(uid, step="secret", login_id=m.text.strip())
            return await m.reply("🔑 Now send your <b>Secret Key / Password / PIN</b>.\n(Your message will be deleted.)")
        if step == "secret":
            secret = m.text.strip().strip("`'\"")
            try:
                await m.delete()
            except Exception:
                pass
            lid = st["login_id"].strip().strip("`'\"")
            w = await db.workers.find_one({"login_id": lid, "active": True}, collation=CI)
            ok = bool(w) and db.check_secret(secret, w["secret_hash"])
            if ok and w.get("tg_id") and w["tg_id"] != uid:
                ok = False
            STATE.pop(uid, None)
            if not ok:
                sett = await db.get_settings()
                a = await db.attempts.find_one_and_update({"user_id": uid}, {"$inc": {"count": 1}},
                                                          upsert=True, return_document=True)
                if a["count"] >= sett["max_login_attempts"]:
                    await db.attempts.update_one({"user_id": uid}, {"$set": {
                        "count": 0, "locked_until": db.now() + timedelta(minutes=sett["lock_minutes"])}})
                await db.log("login_fail", uid, st["login_id"])
                return await m.reply("❌ Invalid Login ID or Secret Key.", reply_markup=kb.verify_kb())
            await db.attempts.delete_one({"user_id": uid})
            await utils.create_session(uid, w["login_id"])
            await db.log("login_ok", uid, w["login_id"])
            t, k = await worker_home_text(uid)
            return await m.reply("🎉 Verified!\n\n" + t, reply_markup=k)
        # admin steps are handled in handlers_admin
        from .handlers_admin import admin_step
        await admin_step(client, m, st)


HELP = """<b>🤖 GuardBot help</b>

<b>Workers</b>
/start – open panel • /logout – end session • /cancel – stop current input
Verify → Login ID → Secret Key → turn "Restrict saving content" ON/OFF.
When turned OFF, protection turns back ON automatically after the configured minutes. Each worker has a daily toggle limit.

<b>Admins</b> – /admin (panel), /addworker id secret [name], /delworker id, /workers, /addadmin user_id, /deladmin user_id

<b>In groups</b> (group admins)
/register – link group to the bot • /status
/ban /unban /kick /mute [mins] /unmute /warn /unwarn /pin /unpin /del /purge (reply)
/lock /unlock – stop/allow members sending messages • /rules /setrules
"""
