"""Helper user-account (userbot) login done entirely through the bot.

Telegram only lets *user accounts* flip "Restrict saving content" reliably, so an admin logs in a helper
account here: phone -> login code -> (2FA password). The session string is stored in MongoDB and the
helper is started automatically on every restart.
"""
import logging
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery, ChatPrivileges
from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
from pyrogram.errors import SessionPasswordNeeded, PhoneCodeInvalid, PhoneCodeExpired, PasswordHashInvalid
from . import config, db, utils, protect
from .handlers_private import STATE

log = logging.getLogger("userbot")
PENDING: dict[int, Client] = {}   # admin_id -> client in the middle of logging in
HELPER = {"client": None, "me": None}


def ub_kb():
    return M([[B("🔑 Login helper account", callback_data="ub:login")],
              [B("👮 Add helper as admin in all groups", callback_data="ub:promote")],
              [B("📊 Status", callback_data="ub:status"), B("🚪 Logout helper", callback_data="ub:logout")],
              [B("⬅️ Admin panel", callback_data="a:home")]])


async def start_saved():
    doc = await db.db.userbot.find_one({"_id": "helper"})
    session = (doc or {}).get("session") or config.SESSION_STRING
    if session:
        await _activate(session)


async def _activate(session: str):
    await stop_helper()
    c = Client("helper", api_id=config.API_ID, api_hash=config.API_HASH, session_string=session,
               in_memory=True, no_updates=True)
    try:
        await c.start()
        HELPER.update(client=c, me=await c.get_me())
        protect.set_user(c)
        log.info("helper logged in as %s", HELPER["me"].id)
        return True
    except Exception as e:
        log.error("helper start failed: %s", e)
        return False


async def stop_helper():
    if HELPER["client"]:
        try:
            await HELPER["client"].stop()
        except Exception:
            pass
    HELPER.update(client=None, me=None)
    protect.set_user(None)


async def ensure_in_group(bot: Client, chat_id: int):
    """Join the helper to the group (via invite link) and promote it with 'Change group info'."""
    c, me = HELPER["client"], HELPER["me"]
    if not c:
        return False, "Helper account not logged in"
    try:
        await bot.get_chat_member(chat_id, me.id)
    except Exception:
        try:
            link = await bot.export_chat_invite_link(chat_id)
            await c.join_chat(link)
        except Exception as e:
            return False, f"join failed: {e}"
    try:
        await bot.promote_chat_member(chat_id, me.id, ChatPrivileges(
            can_change_info=True, can_delete_messages=True, can_restrict_members=True,
            can_pin_messages=True, can_manage_chat=True))
    except Exception as e:
        return False, f"promote failed (bot needs 'Add new admins' right): {e}"
    return True, None


def register(bot: Client):

    @bot.on_callback_query(filters.regex(r"^ub:"))
    async def cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await utils.is_admin(uid):
            return await q.answer("Admins only", show_alert=True)
        act = q.data[3:]
        if act == "home":
            return await q.message.edit_text(await status_text(), reply_markup=ub_kb())
        if act == "status":
            return await q.message.edit_text(await status_text(), reply_markup=ub_kb())
        if act == "login":
            STATE[uid] = {"step": "ub_phone"}
            return await q.message.edit_text(
                "📱 Send the helper account's phone number with country code, e.g. <code>+919876543210</code>\n\n"
                "Use a spare account, not your main one. /cancel to stop.")
        if act == "logout":
            await stop_helper()
            await db.db.userbot.delete_one({"_id": "helper"})
            await db.log("helper_logout", uid)
            return await q.message.edit_text("🚪 Helper account removed.", reply_markup=ub_kb())
        if act == "promote":
            await q.answer("Working…")
            lines = []
            async for g in db.groups.find():
                ok, err = await ensure_in_group(bot, g["chat_id"])
                lines.append(f"{'✅' if ok else '❌'} {g.get('title')} {err or ''}")
            return await q.message.edit_text("\n".join(lines) or "No groups registered.", reply_markup=ub_kb())

    @bot.on_message(filters.private & filters.command("userbot"))
    async def cmd(_, m: Message):
        if not await utils.is_admin(m.from_user.id):
            return await m.reply("⛔ Admins only.")
        await m.reply(await status_text(), reply_markup=ub_kb())


async def status_text():
    me = HELPER["me"]
    if me:
        return (f"🤖 <b>Helper account</b>: ✅ logged in as {me.first_name} (<code>{me.id}</code>)\n"
                "It turns 'Restrict saving content' on/off. It must be admin in each group.")
    return ("🤖 <b>Helper account</b>: ❌ not logged in\n\n"
            "Bots can't change 'Restrict saving content', so log in a spare Telegram account here.")


async def step(bot: Client, m: Message, st: dict):
    """Handles ub_* conversation steps. Returns True if handled."""
    uid, s = m.from_user.id, st["step"]
    if s == "ub_phone":
        phone = m.text.strip().replace(" ", "")
        c = Client(f"login{uid}", api_id=config.API_ID, api_hash=config.API_HASH, in_memory=True, no_updates=True)
        try:
            await c.connect()
            sent = await c.send_code(phone)
        except Exception as e:
            STATE.pop(uid, None)
            try:
                await c.disconnect()
            except Exception:
                pass
            return await m.reply(f"❌ {e}", reply_markup=ub_kb())
        PENDING[uid] = c
        STATE.update_step(uid, step="ub_code", phone=phone, hash=sent.phone_code_hash)
        return await m.reply(
            "📩 Telegram sent a login code to that account.\n\n"
            "⚠️ Send it <b>with spaces</b> between digits, like <code>1 2 3 4 5</code> — "
            "Telegram blocks the code if it is sent plainly.")
    if s == "ub_code":
        c = PENDING.get(uid)
        code = "".join(ch for ch in m.text if ch.isdigit())
        try:
            await m.delete()
        except Exception:
            pass
        try:
            await c.sign_in(st["phone"], st["hash"], code)
        except SessionPasswordNeeded:
            STATE.update_step(uid, step="ub_2fa")
            return await m.reply("🔐 This account has two-step verification. Send its password (it will be deleted).")
        except (PhoneCodeInvalid, PhoneCodeExpired) as e:
            return await m.reply(f"❌ {e.__class__.__name__}. Send the code again or /cancel.")
        except Exception as e:
            return await _fail(m, uid, e)
        return await _finish(m, uid)
    if s == "ub_2fa":
        c = PENDING.get(uid)
        pw = m.text
        try:
            await m.delete()
        except Exception:
            pass
        try:
            await c.check_password(pw)
        except PasswordHashInvalid:
            return await m.reply("❌ Wrong password. Try again or /cancel.")
        except Exception as e:
            return await _fail(m, uid, e)
        return await _finish(m, uid)


async def _fail(m, uid, e):
    STATE.pop(uid, None)
    c = PENDING.pop(uid, None)
    if c:
        try:
            await c.disconnect()
        except Exception:
            pass
    await m.reply(f"❌ Login failed: {e}", reply_markup=ub_kb())


async def _finish(m, uid):
    STATE.pop(uid, None)
    c = PENDING.pop(uid)
    session = await c.export_session_string()
    await c.disconnect()
    await db.db.userbot.update_one({"_id": "helper"}, {"$set": {"session": session, "by": uid, "at": db.now()}},
                                   upsert=True)
    ok = await _activate(session)
    await db.log("helper_login", uid)
    await m.reply(("✅ Helper account logged in! Now tap <b>Add helper as admin in all groups</b>."
                   if ok else "❌ Saved but could not start the session."), reply_markup=ub_kb())
