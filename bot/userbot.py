"""Helper user-account (userbot) login done entirely through the bot.

Telegram only lets *user accounts* flip "Restrict saving content" reliably, so an admin logs in a helper
account here: phone -> login code -> (2FA password). The session string is encrypted and stored in MongoDB
and the helper is started automatically on every restart with dialog peer-cache warmup.
"""
import logging
from pyrogram import Client, filters, enums
from pyrogram.types import Message, CallbackQuery, ChatPrivileges
from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
from pyrogram.errors import (
    SessionPasswordNeeded,
    PhoneCodeInvalid,
    PhoneCodeExpired,
    PasswordHashInvalid,
    UserAlreadyParticipant,
    UserNotParticipant,
)
from . import config, db, utils, protect, keyboards as kb
from .handlers_private import STATE

log = logging.getLogger("userbot")
PENDING: dict[int, Client] = {}   # admin_id -> client in the middle of logging in
HELPER: dict = {"client": None, "me": None}


def ub_kb():
    return M([
        [B("🔑 Login helper account", callback_data="ub:login")],
        [B("👮 Add helper as admin in all groups", callback_data="ub:promote")],
        [B("📊 Status", callback_data="ub:status"), B("🚪 Logout helper", callback_data="ub:logout")],
        [B("⬅️ Admin panel", callback_data="a:home")],
    ])


async def cancel_pending(uid: int):
    """Disconnect and clean up any in-progress helper login client for uid."""
    c = PENDING.pop(uid, None)
    if c:
        try:
            await c.disconnect()
        except Exception:
            pass


async def _warmup_peers(c: Client):
    """Populate in-memory peer cache so group chat_ids resolve immediately after restarts."""
    try:
        async for _ in c.get_dialogs(limit=200):
            pass
    except Exception as e:
        log.warning("helper dialog warmup skipped: %s", e)


async def refresh_peer(chat_id: int, bot: Client | None = None):
    """Try to resolve a group peer in the helper userbot's in-memory session."""
    c = HELPER.get("client")
    if not c:
        return
    await _warmup_peers(c)
    try:
        await c.get_chat(chat_id)
        return
    except Exception:
        pass
    if bot:
        await ensure_in_group(bot, chat_id)


async def start_saved():
    doc = await db.db.userbot.find_one({"_id": "helper"})
    raw = (doc or {}).get("session") or config.SESSION_STRING
    if not raw:
        return
    try:
        session = db.decrypt_session(raw)
    except Exception as e:
        log.error("helper session decrypt failed: %s", e)
        return
    if session:
        await _activate(session)


async def _activate(session: str) -> bool:
    await stop_helper()
    c = Client(
        "helper",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        session_string=session,
        in_memory=True,
        no_updates=True,
    )
    try:
        await c.start()
        me = await c.get_me()
        await _warmup_peers(c)
        HELPER.update(client=c, me=me)
        protect.set_user(c)
        log.info("helper logged in as %s", me.id)
        return True
    except Exception as e:
        log.error("helper start failed: %s", e)
        try:
            await c.stop()
        except Exception:
            pass
        return False


async def stop_helper():
    if HELPER["client"]:
        try:
            await HELPER["client"].stop()
        except Exception:
            pass
    HELPER.update(client=None, me=None)
    protect.set_user(None)


async def _get_invite_link(bot: Client, chat_id: int) -> str:
    """Create a single-use invite link without revoking the group's primary invite link."""
    try:
        inv = await bot.create_chat_invite_link(chat_id, member_limit=1)
        return inv.invite_link
    except Exception:
        return await bot.export_chat_invite_link(chat_id)


async def ensure_in_group(bot: Client, chat_id: int) -> tuple[bool, str | None]:
    """Join the helper to the group (if absent/left/banned) and promote it with 'Change group info'."""
    c, me = HELPER["client"], HELPER["me"]
    if not c or not me:
        return False, "Helper account not logged in"

    need_join = False
    already_admin = False
    try:
        mem = await bot.get_chat_member(chat_id, me.id)
        if mem.status == enums.ChatMemberStatus.OWNER:
            already_admin = True
        elif mem.status == enums.ChatMemberStatus.ADMINISTRATOR:
            if mem.privileges and mem.privileges.can_change_info:
                already_admin = True
        elif mem.status == enums.ChatMemberStatus.BANNED:
            try:
                await bot.unban_chat_member(chat_id, me.id)
            except Exception as e:
                return False, f"unban helper failed: {e}"
            need_join = True
        elif mem.status == enums.ChatMemberStatus.LEFT:
            need_join = True
    except UserNotParticipant:
        need_join = True
    except Exception:
        need_join = True

    if need_join:
        try:
            link = await _get_invite_link(bot, chat_id)
            try:
                await c.join_chat(link)
            except UserAlreadyParticipant:
                pass
        except Exception as e:
            return False, f"join failed: {e}"

    if not already_admin:
        try:
            await bot.promote_chat_member(
                chat_id,
                me.id,
                ChatPrivileges(
                    can_change_info=True,
                    can_manage_chat=True,
                ),
            )
        except Exception as e:
            return False, f"promote failed (bot needs 'Add new admins' right): {e}"

    # Ensure helper's in-memory peer cache knows this group immediately
    try:
        await c.get_chat(chat_id)
    except Exception:
        await _warmup_peers(c)

    return True, None


def register(bot: Client):

    @bot.on_callback_query(filters.regex(r"^ub:"))
    async def cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await utils.is_admin(uid):
            return await utils.safe_answer(q, "Admins only", show_alert=True)
        act = q.data[3:]
        if act in ("home", "status", "cancel"):
            if act == "cancel":
                STATE.pop(uid, None)
                await cancel_pending(uid)
            await utils.safe_answer(q, "Status refreshed" if act == "status" else "")
            return await utils.safe_edit(q.message, await status_text(), reply_markup=ub_kb())
        if act == "login":
            await cancel_pending(uid)
            STATE[uid] = {"step": "ub_phone"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                "📱 Send the helper account's phone number with country code, e.g. <code>+919876543210</code>\n\n"
                "Use a spare account, not your main one.",
                reply_markup=kb.cancel_kb("ub:cancel"),
            )
        if act == "logout":
            await cancel_pending(uid)
            await stop_helper()
            await db.db.userbot.delete_one({"_id": "helper"})
            await db.log("helper_logout", uid)
            await utils.safe_answer(q, "Helper logged out")
            return await utils.safe_edit(q.message, "🚪 Helper account removed.", reply_markup=ub_kb())
        if act == "promote":
            if not HELPER["client"]:
                return await utils.safe_answer(q, "Log in a helper account first.", show_alert=True)
            await utils.safe_answer(q, "Promoting helper in registered groups…")
            lines = []
            async for g in db.groups.find({"active": True}):
                ok, err = await ensure_in_group(bot, g["chat_id"])
                title = utils.esc(g.get("title") or g["chat_id"])
                detail = f" — {utils.esc(err)}" if err else ""
                lines.append(f"{'✅' if ok else '❌'} {title}{detail}")
            body = "\n".join(lines) if lines else "No groups registered yet. Send /register in a group."
            if len(body) > 3900:
                body = body[:3850] + "\n… (truncated)"
            return await utils.safe_edit(q.message, body, reply_markup=ub_kb())

    @bot.on_message(filters.private & filters.command("userbot"))
    async def cmd(_, m: Message):
        if not await utils.is_admin(m.from_user.id):
            return await m.reply("⛔ Admins only.")
        await m.reply(await status_text(), reply_markup=ub_kb())


async def status_text() -> str:
    me = HELPER["me"]
    if me:
        name = utils.esc(me.first_name or "Helper")
        return (
            f"🤖 <b>Helper account</b>: ✅ logged in as {name} (<code>{me.id}</code>)\n"
            "It turns 'Restrict saving content' on/off. It must be admin in each group."
        )
    return (
        "🤖 <b>Helper account</b>: ❌ not logged in\n\n"
        "Bots can't reliably change 'Restrict saving content', so log in a spare Telegram account here."
    )


async def step(bot: Client, m: Message, st: dict):
    """Handles ub_* conversation steps."""
    uid, s = m.from_user.id, st["step"]
    if s == "ub_phone":
        phone = m.text.strip().replace(" ", "")
        await cancel_pending(uid)
        c = Client(
            f"login{uid}",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            in_memory=True,
            no_updates=True,
        )
        try:
            await c.connect()
            sent = await c.send_code(phone)
        except Exception as e:
            STATE.pop(uid, None)
            try:
                await c.disconnect()
            except Exception:
                pass
            return await m.reply(f"❌ {utils.esc(e)}", reply_markup=ub_kb())
        PENDING[uid] = c
        STATE.update_step(uid, step="ub_code", phone=phone, hash=sent.phone_code_hash)
        return await m.reply(
            "📩 Telegram sent a login code to that account.\n\n"
            "⚠️ Send it <b>with spaces</b> between digits, like <code>1 2 3 4 5</code> — "
            "Telegram blocks the code if it is sent plainly.",
            reply_markup=kb.cancel_kb("ub:cancel"),
        )

    if s == "ub_code":
        c = PENDING.get(uid)
        try:
            await m.delete()
        except Exception:
            pass
        if not c:
            STATE.pop(uid, None)
            return await m.reply(
                "⚠️ Login session expired (bot restarted). Please tap <b>Login helper account</b> again.",
                reply_markup=ub_kb(),
            )
        code = "".join(ch for ch in m.text if ch.isdigit())
        if not code:
            return await m.reply("❌ No digits found. Send the code with spaces (e.g. <code>1 2 3 4 5</code>).",
                                 reply_markup=kb.cancel_kb("ub:cancel"))
        try:
            await c.sign_in(st["phone"], st["hash"], code)
        except SessionPasswordNeeded:
            STATE.update_step(uid, step="ub_2fa")
            return await m.reply(
                "🔐 This account has two-step verification. Send its password (your message will be deleted).",
                reply_markup=kb.cancel_kb("ub:cancel"),
            )
        except (PhoneCodeInvalid, PhoneCodeExpired) as e:
            return await m.reply(
                f"❌ {utils.esc(e.__class__.__name__)}. Send the code again or tap Cancel.",
                reply_markup=kb.cancel_kb("ub:cancel"),
            )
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
        if not c:
            STATE.pop(uid, None)
            return await m.reply(
                "⚠️ Login session expired (bot restarted). Please tap <b>Login helper account</b> again.",
                reply_markup=ub_kb(),
            )
        try:
            await c.check_password(pw)
        except PasswordHashInvalid:
            return await m.reply("❌ Wrong password. Try again or tap Cancel.",
                                 reply_markup=kb.cancel_kb("ub:cancel"))
        except Exception as e:
            return await _fail(m, uid, e)
        return await _finish(m, uid)


async def _fail(m: Message, uid: int, e: Exception):
    STATE.pop(uid, None)
    await cancel_pending(uid)
    await m.reply(f"❌ Login failed: {utils.esc(e)}", reply_markup=ub_kb())


async def _finish(m: Message, uid: int):
    STATE.pop(uid, None)
    c = PENDING.pop(uid, None)
    if not c:
        return await m.reply("❌ Login client closed unexpectedly.", reply_markup=ub_kb())
    session = await c.export_session_string()
    await c.disconnect()
    encrypted = db.encrypt_session(session)
    await db.db.userbot.update_one(
        {"_id": "helper"},
        {"$set": {"session": encrypted, "by": uid, "at": db.now()}},
        upsert=True,
    )
    ok = await _activate(session)
    await db.log("helper_login", uid)
    await m.reply(
        "✅ Helper account logged in! Now tap <b>Add helper as admin in all groups</b>."
        if ok else "❌ Saved but could not start the session.",
        reply_markup=ub_kb(),
    )
