"""Livegram-style user-to-admin live support chat system.

Users tap 'Talk with Admin' (/support) -> every text/media message they send is forwarded to the
configured Support Group/Channel (or to all admins in DM if unset).
Admins simply swipe/reply directly to the forwarded message (or tap Reply) to send their response
straight back to the user's DM. Admins can also block/unblock abusive users.
"""
import logging
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery
from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
from . import config, db, utils, keyboards as kb
from .handlers_private import STATE

log = logging.getLogger("support")


def user_support_kb():
    return M([
        [B("🔴 End Support Chat", callback_data="sup:end")],
        [B("💎 Buy Subscription", callback_data="pay:start")],
    ])


def admin_ticket_kb(user_id: int, blocked: bool = False):
    block_btn = (
        B("✅ Unblock User", callback_data=f"supadm:unblock:{user_id}")
        if blocked
        else B("🚫 Block User", callback_data=f"supadm:block:{user_id}")
    )
    return M([
        [B("💬 Reply to User", callback_data=f"supadm:reply:{user_id}"), block_btn],
    ])


async def _support_targets() -> list[int]:
    """Return destination chat IDs for incoming Livegram messages."""
    st = await db.get_settings()
    ch = int(st.get("support_chat_id") or 0)
    if ch:
        return [ch]
    targets = set(config.OWNER_IDS)
    async for a in db.admins.find():
        targets.add(int(a["user_id"]))
    return sorted(targets)


async def _support_admin_view() -> tuple[str, M]:
    st = await db.get_settings()
    ch = int(st.get("support_chat_id") or 0)
    blocked_cnt = await db.support_blocked.count_documents({})
    active_chats = sum(1 for v in STATE.values() if isinstance(v, dict) and v.get("step") == "support_chat")
    ch_str = f"<code>{ch}</code>" if ch else "<i>Owner &amp; Admin DMs (default)</i>"
    text = (
        "💬 <b>Live Support (Livegram Mode)</b>\n\n"
        f"Support Destination: {ch_str}\n"
        f"Active User Chats: <b>{active_chats}</b>\n"
        f"Blocked Users: <b>{blocked_cnt}</b>\n\n"
        "<i>How to reply: Swipe/reply directly to any forwarded user message, or tap its Reply button. "
        "You can also run <code>/setsupportchat</code> inside a support group to route all user messages there.</i>"
    )
    rows = [
        [B("📢 Set Support Group/Channel", callback_data="supadm:setchat")],
        [B(f"🚫 Blocked Users ({blocked_cnt})", callback_data="supadm:blocked")],
        [B("✏️ Edit Support Welcome Text", callback_data="a:set:support_welcome_text")],
        [B("🔄 Refresh", callback_data="supadm:home"), B("⬅️ Admin panel", callback_data="a:home")],
    ]
    return text, M(rows)


async def _blocked_view() -> tuple[str, M]:
    docs = [d async for d in db.support_blocked.find().limit(25)]
    rows = [
        [B(f"✅ Unblock {d['user_id']}", callback_data=f"supadm:unblock:{d['user_id']}")]
        for d in docs
    ]
    rows.append([B("⬅️ Live Support", callback_data="supadm:home")])
    text = (
        f"🚫 <b>Blocked Support Users ({len(docs)})</b>\n\nTap a user to unblock them:"
        if docs
        else "🚫 <b>Blocked Support Users</b>\n\nNo blocked users."
    )
    return text, M(rows)


async def _deliver_admin_reply(client: Client, target_uid: int, m: Message) -> tuple[bool, str | None]:
    """Send an admin's text or media reply straight to the user's DM."""
    reply_kb = M([
        [B("💬 Reply to Admin", callback_data="sup:start"), B("🔴 End Chat", callback_data="sup:end")],
    ])
    try:
        if m.text:
            await client.send_message(
                target_uid,
                f"📩 <b>Admin Reply:</b>\n\n{utils.esc(m.text)}",
                reply_markup=reply_kb,
            )
        else:
            await client.send_message(target_uid, "📩 <b>Admin sent a reply:</b>")
            await m.copy(target_uid, reply_markup=reply_kb)
        await db.log("support_reply", m.from_user.id if m.from_user else None, extra=f"to={target_uid}")
        return True, None
    except Exception as e:
        return False, str(e)


async def relay_user_message(client: Client, m: Message) -> bool:
    """Relay a user's message to the support group or admin DMs (Livegram style)."""
    uid = m.from_user.id
    if await db.support_blocked.find_one({"user_id": uid}):
        STATE.pop(uid, None)
        await m.reply("⛔ You are blocked from using live support.")
        return True

    full_name = " ".join(x for x in (m.from_user.first_name, m.from_user.last_name) if x) or str(uid)
    uname = f"@{utils.esc(m.from_user.username)}" if m.from_user.username else "no username"
    targets = await _support_targets()
    delivered = 0

    for dest in targets:
        try:
            header = (
                f"💬 <b>Message from {utils.esc(full_name)}</b> ({uname}) [<code>{uid}</code>]\n"
                "<i>Swipe/reply to this message or tap Reply below to answer.</i>"
            )
            if m.text:
                sent = await client.send_message(
                    dest,
                    f"{header}\n\n{utils.esc(m.text)}",
                    reply_markup=admin_ticket_kb(uid),
                )
                await db.support_map.update_one(
                    {"admin_chat_id": dest, "admin_msg_id": sent.id},
                    {"$set": {"user_id": uid, "user_name": full_name, "created_at": db.now()}},
                    upsert=True,
                )
            else:
                card = await client.send_message(dest, header, reply_markup=admin_ticket_kb(uid))
                copied = await m.copy(dest)
                for mid in (card.id, copied.id):
                    await db.support_map.update_one(
                        {"admin_chat_id": dest, "admin_msg_id": mid},
                        {"$set": {"user_id": uid, "user_name": full_name, "created_at": db.now()}},
                        upsert=True,
                    )
            delivered += 1
        except Exception as e:
            log.warning("Support relay to %s failed: %s", dest, e)

    if delivered:
        await m.reply(
            "✅ <b>Message sent to Admin.</b> Please wait here for a reply — you can send more messages or tap End Support Chat.",
            reply_markup=user_support_kb(),
        )
    else:
        await m.reply("❌ Could not reach admin right now. Please try again later.", reply_markup=user_support_kb())
    return True


async def admin_step(client: Client, m: Message, st: dict) -> bool:
    """Handle admin Livegram steps (sup_reply:<uid>, sup_setchat)."""
    uid = m.from_user.id
    step = st.get("step", "")

    if step.startswith("sup_reply:"):
        target_uid = int(step.split(":", 1)[1])
        STATE.pop(uid, None)
        ok, err = await _deliver_admin_reply(client, target_uid, m)
        if ok:
            await m.reply(
                f"✅ Reply sent to user <code>{target_uid}</code>.",
                reply_markup=M([[B("💬 Send another reply", callback_data=f"supadm:reply:{target_uid}")]]),
            )
        else:
            await m.reply(f"❌ Could not deliver reply to <code>{target_uid}</code>: {utils.esc(err)}")
        return True

    if step == "sup_setchat":
        raw = (m.text or "").strip()
        if raw.lower() in ("0", "clear", "dm", "default"):
            STATE.pop(uid, None)
            await db.set_setting("support_chat_id", 0)
            t, k = await _support_admin_view()
            await m.reply("✅ Support messages will now go to Admin DMs.\n\n" + t, reply_markup=k)
            return True
        if not raw.lstrip("-").isdigit():
            await m.reply(
                "❌ Send a numeric group/channel ID (e.g. <code>-1001234567890</code>), or <code>clear</code> for Admin DMs.",
                reply_markup=kb.cancel_kb("supadm:home"),
            )
            return True
        ch_id = int(raw)
        STATE.pop(uid, None)
        await db.set_setting("support_chat_id", ch_id)
        await db.log("setting", uid, extra={"support_chat_id": ch_id})
        t, k = await _support_admin_view()
        await m.reply(f"✅ Support chat set to <code>{ch_id}</code>.\n\n" + t, reply_markup=k)
        return True

    return False


def register(bot: Client):

    # ---------- user commands ----------
    @bot.on_message(filters.private & filters.command(["support", "contact"]))
    async def support_cmd(_, m: Message):
        uid = m.from_user.id
        if await db.support_blocked.find_one({"user_id": uid}):
            return await m.reply("⛔ You are blocked from using live support.")
        STATE[uid] = {"step": "support_chat"}
        st = await db.get_settings()
        await m.reply(st.get("support_welcome_text") or config.DEFAULT_SUPPORT_WELCOME_TEXT, reply_markup=user_support_kb())

    # ---------- admin command to route Livegram support to a group/channel ----------
    @bot.on_message(filters.command("setsupportchat"))
    async def set_support_chat(_, m: Message):
        uid = m.from_user.id if m.from_user else 0
        if uid and not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        if len(m.command) >= 2 and m.command[1].lstrip("-").isdigit():
            ch_id = int(m.command[1])
        else:
            ch_id = m.chat.id
        await db.set_setting("support_chat_id", ch_id)
        await db.log("setting", uid or ch_id, extra={"support_chat_id": ch_id})
        await m.reply(f"✅ Live support messages (Livegram mode) will now be relayed to <code>{ch_id}</code>.")

    # ---------- user support callbacks (sup:*) ----------
    @bot.on_callback_query(filters.regex(r"^sup:"))
    async def sup_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        action = q.data[4:]
        if action == "start":
            if await db.support_blocked.find_one({"user_id": uid}):
                return await utils.safe_answer(q, "⛔ You are blocked from live support.", show_alert=True)
            STATE[uid] = {"step": "support_chat"}
            st = await db.get_settings()
            await utils.safe_answer(q, "Live support chat opened")
            return await utils.safe_edit(
                q.message,
                st.get("support_welcome_text") or config.DEFAULT_SUPPORT_WELCOME_TEXT,
                reply_markup=user_support_kb(),
            )
        if action == "end":
            STATE.pop(uid, None)
            await utils.safe_answer(q, "Support chat ended")
            from .handlers_private import get_start_text, worker_home_text
            if await utils.get_session(uid):
                t, k = await worker_home_text(uid)
                return await utils.safe_edit(q.message, t, reply_markup=k)
            mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
            return await utils.safe_edit(q.message, await get_start_text(mention), reply_markup=kb.verify_kb())

    # ---------- admin support callbacks (supadm:*) ----------
    @bot.on_callback_query(filters.regex(r"^supadm:"))
    async def supadm_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await utils.is_admin(uid):
            return await utils.safe_answer(q, "⛔ Admins only.", show_alert=True)
        parts = q.data.split(":")
        action = parts[1]

        if action == "home":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _support_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if action == "setchat":
            STATE[uid] = {"step": "sup_setchat"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                "📢 <b>Set Live Support Group / Channel</b>\n\n"
                "Send the numeric group/channel ID (e.g. <code>-1001234567890</code>), send <code>clear</code> to receive messages in Admin DMs, "
                "or run <code>/setsupportchat</code> directly inside your support group.",
                reply_markup=kb.cancel_kb("supadm:home"),
            )

        if action == "blocked":
            await utils.safe_answer(q)
            t, k = await _blocked_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if action == "reply" and len(parts) >= 3:
            target_uid = int(parts[2])
            STATE[uid] = {"step": f"sup_reply:{target_uid}"}
            await utils.safe_answer(q, f"Type your reply for user {target_uid}")
            return await bot.send_message(
                uid,
                f"✍️ <b>Reply to User <code>{target_uid}</code></b>\n\n"
                "Send your text, photo, or file now and it will be delivered directly to the user.",
                reply_markup=kb.cancel_kb("supadm:home"),
            )

        if action == "block" and len(parts) >= 3:
            target_uid = int(parts[2])
            await db.support_blocked.update_one(
                {"user_id": target_uid},
                {"$set": {"user_id": target_uid, "blocked_by": uid, "at": db.now()}},
                upsert=True,
            )
            STATE.pop(target_uid, None)
            await db.log("support_block", uid, extra=target_uid)
            await utils.safe_answer(q, f"Blocked user {target_uid}", show_alert=True)
            return await utils.safe_edit(q.message, q.message.text or "Blocked", reply_markup=admin_ticket_kb(target_uid, blocked=True))

        if action == "unblock" and len(parts) >= 3:
            target_uid = int(parts[2])
            await db.support_blocked.delete_one({"user_id": target_uid})
            await db.log("support_unblock", uid, extra=target_uid)
            await utils.safe_answer(q, f"Unblocked user {target_uid}")
            t, k = await _blocked_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

    # ---------- Livegram swipe-to-reply handler (works in Admin DMs and Support Group) ----------
    @bot.on_message(filters.reply & ~filters.regex(r"^/"), group=2)
    async def admin_swipe_reply(client, m: Message):
        if not m.from_user or not m.reply_to_message:
            return
        if not await utils.is_admin(m.from_user.id):
            return
        mapping = await db.support_map.find_one({
            "admin_chat_id": m.chat.id,
            "admin_msg_id": m.reply_to_message.id,
        })
        if not mapping:
            return
        target_uid = int(mapping["user_id"])
        ok, err = await _deliver_admin_reply(client, target_uid, m)
        if ok:
            await m.reply(f"✅ Sent reply to <b>{utils.esc(mapping.get('user_name') or target_uid)}</b> (<code>{target_uid}</code>).")
        else:
            await m.reply(f"❌ Failed to deliver reply: {utils.esc(err)}")

    # ---------- Non-text media relay when user is in active Livegram support chat ----------
    @bot.on_message(filters.private & ~filters.text, group=2)
    async def user_media_relay(client, m: Message):
        if not m.from_user:
            return
        uid = m.from_user.id
        st = STATE.get(uid)
        if not st:
            return
        step = st.get("step", "")
        if step == "support_chat":
            await relay_user_message(client, m)
        elif step.startswith("sup_reply:") and await utils.is_admin(uid):
            await admin_step(client, m, st)
