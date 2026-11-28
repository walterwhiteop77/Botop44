"""Private chat: worker login flow + protection controls."""
import asyncio
import logging
from datetime import timedelta
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery
from pymongo import ReturnDocument
from . import db, utils, protect, keyboards as kb

log = logging.getLogger("handlers_private")


class _State(dict):
    """Conversation state kept in memory AND MongoDB, so a restart/sleep doesn't lose a login."""

    async def load(self):
        async for d in db.db.states.find():
            dict.__setitem__(self, d["_id"], d["s"])

    def _save(self, k):
        v = dict.get(self, k)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        coro = (
            db.db.states.replace_one({"_id": k}, {"_id": k, "s": v}, upsert=True)
            if v is not None
            else db.db.states.delete_one({"_id": k})
        )
        task = loop.create_task(coro)
        task.add_done_callback(self._log_error)

    @staticmethod
    def _log_error(task: asyncio.Task):
        try:
            task.result()
        except Exception as e:
            log.warning("state persistence failed: %s", e)

    def __setitem__(self, k, v):
        dict.__setitem__(self, k, v)
        self._save(k)

    def pop(self, k, *a):
        existed = k in self
        r = dict.pop(self, k, *a)
        if existed:
            self._save(k)
        return r

    def update_step(self, k, **kw):
        self[k] = {**dict.get(self, k, {}), **kw}


STATE = _State()
CI = db.CI

from . import config

NOT_AUTH = config.DEFAULT_START_TEXT


async def get_start_text(mention: str = "there") -> str:
    st = await db.get_settings()
    tpl = st.get("start_text") or config.DEFAULT_START_TEXT
    try:
        return tpl.replace("{mention}", mention)
    except Exception:
        return tpl


async def get_help_text() -> str:
    st = await db.get_settings()
    return st.get("help_text") or config.DEFAULT_HELP_TEXT


async def worker_home_text(user_id: int):
    s = await utils.get_session(user_id)
    st = await db.get_settings()
    used = await utils.used_today(s["login_id"])
    groups = [g async for g in db.groups.find({"active": True})]
    left = max(st["daily_limit"] - used, 0)
    auto_text = f"{st['auto_on_minutes']} min" if st["auto_on_minutes"] > 0 else "Disabled"
    text = (
        f"✅ Logged in as <code>{utils.esc(s['login_id'])}</code>\n"
        f"Session expires in {utils.fmt_left(s['expires_at'])}\n"
        f"Auto-ON after: {auto_text} • Daily unlock limit: {st['daily_limit']}\n\n"
        + ("Choose a group:" if groups else "No groups yet. Add me to a group as admin and send /register there.")
    )
    return text, kb.worker_home(groups, left, st["daily_limit"])


def _group_status_text(g: dict) -> str:
    state = "🟢 ON" if g.get("protected") else "🔴 OFF"
    extra = (
        f"\nAuto-ON in: {utils.fmt_left(g.get('on_at'))}"
        if not g.get("protected") and g.get("on_at")
        else ""
    )
    title = utils.esc(g.get("title") or g["chat_id"])
    return f"👥 <b>{title}</b>\nRestrict saving content: {state}{extra}"


async def _clear_flow(uid: int):
    STATE.pop(uid, None)
    from . import userbot
    await userbot.cancel_pending(uid)


def register(app: Client):

    @app.on_message(filters.private & filters.command("start"))
    async def start(_, m: Message):
        uid = m.from_user.id
        await _clear_flow(uid)
        if await utils.get_session(uid):
            t, k = await worker_home_text(uid)
            return await m.reply(t, reply_markup=k)
        extra = "\n\n🛡 You are an admin — use /admin." if await utils.is_admin(uid) else ""
        welcome = await get_start_text(m.from_user.mention)
        await m.reply(f"{welcome}{extra}", reply_markup=kb.verify_kb())

    @app.on_message(filters.private & filters.command("cancel"))
    async def cancel(_, m: Message):
        await _clear_flow(m.from_user.id)
        if await utils.get_session(m.from_user.id):
            t, k = await worker_home_text(m.from_user.id)
            return await m.reply("❎ Cancelled.\n\n" + t, reply_markup=k)
        await m.reply("❎ Cancelled.", reply_markup=kb.verify_kb())

    @app.on_message(filters.private & filters.command("logout"))
    async def logout_cmd(_, m: Message):
        await _clear_flow(m.from_user.id)
        await db.sessions.delete_one({"user_id": m.from_user.id})
        await m.reply("🚪 Logged out.", reply_markup=kb.verify_kb())

    @app.on_message(filters.private & filters.command("help"))
    async def help_cmd(_, m: Message):
        logged_in = bool(await utils.get_session(m.from_user.id))
        await m.reply(await get_help_text(), reply_markup=kb.help_kb(logged_in))

    @app.on_callback_query(filters.regex(r"^help$"))
    async def help_cb(_, q: CallbackQuery):
        logged_in = bool(await utils.get_session(q.from_user.id))
        await utils.safe_answer(q)
        await utils.safe_edit(q.message, await get_help_text(), reply_markup=kb.help_kb(logged_in))

    @app.on_callback_query(filters.regex(r"^noop$"))
    async def noop(_, q: CallbackQuery):
        await utils.safe_answer(q, "Daily unlock counter (turning ON is always free)")

    @app.on_callback_query(filters.regex(r"^cancel$"))
    async def cancel_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        await _clear_flow(uid)
        await utils.safe_answer(q, "Cancelled")
        if await utils.get_session(uid):
            t, k = await worker_home_text(uid)
            return await utils.safe_edit(q.message, t, reply_markup=k)
        mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
        await utils.safe_edit(q.message, await get_start_text(mention), reply_markup=kb.verify_kb())

    @app.on_callback_query(filters.regex(r"^verify$"))
    async def verify(_, q: CallbackQuery):
        uid = q.from_user.id
        a = await db.attempts.find_one({"user_id": uid})
        locked_until = db.ensure_utc(a.get("locked_until")) if a else None
        if locked_until and locked_until > db.now():
            return await utils.safe_answer(
                q,
                f"Too many failed attempts. Try again in {utils.fmt_left(locked_until)}.",
                show_alert=True,
            )
        STATE[uid] = {"step": "login_id"}
        await utils.safe_answer(q)
        await utils.safe_edit(
            q.message,
            "🆔 Send your <b>unique Login ID</b>.\n\nTap Cancel or send /cancel to stop.",
            reply_markup=kb.cancel_kb("cancel"),
        )

    @app.on_callback_query(filters.regex(r"^logout$"))
    async def logout(_, q: CallbackQuery):
        await _clear_flow(q.from_user.id)
        await db.sessions.delete_one({"user_id": q.from_user.id})
        await utils.safe_answer(q, "Logged out")
        mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
        await utils.safe_edit(q.message, "🚪 Logged out.\n\n" + await get_start_text(mention), reply_markup=kb.verify_kb())

    @app.on_callback_query(filters.regex(r"^home$"))
    async def home(_, q: CallbackQuery):
        if not await utils.get_session(q.from_user.id):
            await utils.safe_answer(q, "Session expired")
            mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
            return await utils.safe_edit(q.message, "⌛ Session expired.\n\n" + await get_start_text(mention), reply_markup=kb.verify_kb())
        await utils.safe_answer(q, "Refreshed")
        t, k = await worker_home_text(q.from_user.id)
        await utils.safe_edit(q.message, t, reply_markup=k)

    @app.on_callback_query(filters.regex(r"^g:(-?\d+)$"))
    async def group_view(_, q: CallbackQuery):
        if not await utils.get_session(q.from_user.id):
            await utils.safe_answer(q, "Session expired")
            mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
            return await utils.safe_edit(q.message, "⌛ Session expired.\n\n" + await get_start_text(mention), reply_markup=kb.verify_kb())
        cid = int(q.matches[0].group(1))
        g = await db.groups.find_one({"chat_id": cid, "active": True})
        if not g:
            return await utils.safe_answer(q, "Group not found or removed", show_alert=True)
        await utils.safe_answer(q)
        await protect.sync_status(cid)
        g = await db.groups.find_one({"chat_id": cid}) or g
        await utils.safe_edit(q.message, _group_status_text(g), reply_markup=kb.group_kb(cid, bool(g.get("protected"))))

    @app.on_callback_query(filters.regex(r"^(on|off):(-?\d+)$"))
    async def toggle(_, q: CallbackQuery):
        uid = q.from_user.id
        s = await utils.get_session(uid)
        if not s:
            await utils.safe_answer(q, "Session expired")
            return await utils.safe_edit(q.message, "⌛ Session expired.\n\n" + NOT_AUTH, reply_markup=kb.verify_kb())

        action, cid = q.matches[0].group(1), int(q.matches[0].group(2))
        g = await db.groups.find_one({"chat_id": cid, "active": True})
        if not g:
            return await utils.safe_answer(q, "Group not found", show_alert=True)

        async with protect.get_lock(cid):
            st = await db.get_settings()
            reserved = False
            left = max(st["daily_limit"] - await utils.used_today(s["login_id"]), 0)

            if action == "off":
                allowed, new_used = await utils.reserve_usage(s["login_id"], st["daily_limit"])
                if not allowed:
                    return await utils.safe_answer(
                        q,
                        f"❌ Daily unlock limit reached ({st['daily_limit']}/day). Try tomorrow.",
                        show_alert=True,
                    )
                reserved = True
                left = max(st["daily_limit"] - new_used, 0)

            await utils.safe_answer(q, "Working…")

            if action == "on":
                ok, res = await protect.turn_on(cid, uid, s["login_id"])
                msg = (
                    "🟢 Restriction turned <b>ON</b>."
                    if ok
                    else f"❌ Failed: {utils.esc(res)}\nMake sure the helper/bot is admin with 'Change group info' right."
                )
            else:
                ok, res = await protect.turn_off(cid, uid, s["login_id"])
                if not ok and reserved:
                    await utils.refund_usage(s["login_id"])
                    left = max(st["daily_limit"] - await utils.used_today(s["login_id"]), 0)
                if ok:
                    mins = int(st.get("auto_on_minutes", 0) or 0)
                    auto_note = (
                        f"It turns back ON automatically in {mins} min."
                        if mins > 0
                        else "Auto-ON is disabled (turn it back ON manually)."
                    )
                    msg = f"🔴 Restriction turned <b>OFF</b>. {auto_note}"
                else:
                    msg = f"❌ Failed: {utils.esc(res)}"

            msg += f"\nUnlocks left today: {left}/{st['daily_limit']}"
            g = await db.groups.find_one({"chat_id": cid}) or g
            await utils.safe_edit(
                q.message,
                f"👥 <b>{utils.esc(g.get('title') or cid)}</b>\n\n{msg}",
                reply_markup=kb.group_kb(cid, bool(g.get("protected"))),
            )

    # ---------- text steps (login + admin + userbot inputs) ----------
    @app.on_message(filters.private & filters.text & ~filters.regex(r"^/"), group=1)
    async def steps(client, m: Message):
        uid = m.from_user.id
        st = STATE.get(uid)
        if not st:
            return
        step = st["step"]
        if step == "login_id":
            STATE.update_step(uid, step="secret", login_id=m.text.strip())
            return await m.reply(
                "🔑 Now send your <b>Secret Key / Password / PIN</b>.\n(Your message will be deleted.)",
                reply_markup=kb.cancel_kb("cancel"),
            )
        if step == "secret":
            secret = m.text.strip().strip("`'\"")
            try:
                await m.delete()
            except Exception:
                pass
            lid = st["login_id"].strip().strip("`'\"")
            w = await db.workers.find_one({"login_id": lid, "active": True}, collation=CI)
            ok = bool(w) and await db.check_secret_async(secret, w["secret_hash"])
            if ok and w.get("tg_id") and w["tg_id"] != uid:
                ok = False
            STATE.pop(uid, None)
            if not ok:
                sett = await db.get_settings()
                a = await db.attempts.find_one_and_update(
                    {"user_id": uid},
                    {"$inc": {"count": 1}},
                    upsert=True,
                    return_document=ReturnDocument.AFTER,
                )
                if a["count"] >= sett["max_login_attempts"]:
                    await db.attempts.update_one(
                        {"user_id": uid},
                        {"$set": {"count": 0, "locked_until": db.now() + timedelta(minutes=sett["lock_minutes"])}},
                    )
                await db.log("login_fail", uid, lid)
                return await m.reply("❌ Invalid Login ID or Secret Key.", reply_markup=kb.verify_kb())
            await db.attempts.delete_one({"user_id": uid})
            await utils.create_session(uid, w["login_id"])
            await db.log("login_ok", uid, w["login_id"])
            t, k = await worker_home_text(uid)
            return await m.reply("🎉 Verified!\n\n" + t, reply_markup=k)
        if step == "support_chat":
            from . import support
            if await support.relay_user_message(client, m):
                return
        if step.startswith("pay_"):
            from . import payments
            if await payments.user_step(client, m, st):
                return
        # admin, userbot & live support admin steps are handled in handlers_admin
        from .handlers_admin import admin_step
        await admin_step(client, m, st)


HELP = """<b>🤖 GuardBot help</b>

<b>Members (Subscriptions)</b>
/buy or /subscribe – buy a monthly/weekly pass with Google Pay recharge code or Amazon gift card
/mysub – view your active membership status & expiry time
Paid members receive a single-use join link as regular group members only (no worker controls) and are automatically removed when their subscription ends.

<b>Workers</b>
/start – open panel • /logout – end session • /cancel – stop current input
Worker Verify → Login ID → Secret Key → turn "Restrict saving content" ON/OFF.
When turned OFF, protection turns back ON automatically after the configured minutes.
Each worker has a daily OFF unlock limit (turning protection back ON is always free).

<b>Admins</b> – /admin (panel), /userbot, /setpaychannel, /addworker id secret [name], /delworker id, /bindworker id tg_id, /workers, /addadmin user_id, /deladmin user_id

<b>In groups</b> (group admins)
/register – link group to the bot • /status
/ban /unban /kick /mute [mins] /unmute /warn /unwarn /pin /unpin /del /purge (reply or @user/id)
/lock /unlock – stop/allow members sending messages • /rules /setrules
"""
