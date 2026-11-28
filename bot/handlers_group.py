"""Group management commands."""
import asyncio
from datetime import timedelta
from pyrogram import Client, filters, enums
from pyrogram.errors import FloodWait
from pyrogram.types import Message, ChatPermissions
from . import db, utils, protect

LOCKED = ChatPermissions(can_send_messages=False)
OPEN = ChatPermissions(
    can_send_messages=True,
    can_send_media_messages=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
    can_send_polls=True,
    can_invite_users=True,
)
MAX_PURGE = 500


async def is_group_admin(client: Client, chat_id: int, user_id: int) -> bool:
    if await utils.is_admin(user_id):
        return True
    try:
        mem = await client.get_chat_member(chat_id, user_id)
        return mem.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER)
    except Exception:
        return False


async def resolve_target(client: Client, m: Message):
    """Resolve moderation target from replied message OR command argument (@username / user_id)."""
    if m.reply_to_message and m.reply_to_message.from_user:
        return m.reply_to_message.from_user, m.command[1:]
    if len(m.command) >= 2:
        arg = m.command[1]
        try:
            u = await client.get_users(int(arg) if arg.lstrip("-").isdigit() else arg)
            if isinstance(u, list):
                u = u[0] if u else None
            return u, m.command[2:]
        except Exception:
            return None, m.command[1:]
    return None, []


def register(app: Client):
    grp = filters.group

    @app.on_message((grp | filters.channel) & filters.command("register"))
    async def reg(c: Client, m: Message):
        is_channel = m.chat.type == enums.ChatType.CHANNEL
        if not is_channel and (not m.from_user or not await is_group_admin(c, m.chat.id, m.from_user.id)):
            return await m.reply("⛔ Group admins only.")
        protected = bool(m.chat.has_protected_content)
        title = m.chat.title or str(m.chat.id)
        try:
            full_chat = await c.get_chat(m.chat.id)
            if full_chat and full_chat.has_protected_content is not None:
                protected = bool(full_chat.has_protected_content)
            if full_chat and full_chat.title:
                title = full_chat.title
        except Exception:
            pass
        await db.groups.update_one(
            {"chat_id": m.chat.id},
            {"$set": {"title": title, "active": True, "protected": protected}},
            upsert=True,
        )
        from . import userbot
        ok, err = await userbot.ensure_in_group(c, m.chat.id)
        note = "Helper account added as admin ✅" if ok else f"Helper account: {utils.esc(err)}"
        label = "Channel" if is_channel else "Group"
        await m.reply(
            f"✅ {label} registered. Paid subscriptions, instant link revocation, and worker controls are ready.\n" + note
        )

    @app.on_message(grp & filters.command("status"))
    async def status(_, m: Message):
        g = await db.groups.find_one({"chat_id": m.chat.id, "active": True})
        if not g:
            return await m.reply("Not registered. Admin: /register")
        await protect.sync_status(m.chat.id)
        g = await db.groups.find_one({"chat_id": m.chat.id}) or g
        extra = (
            f" (auto-ON in {utils.fmt_left(g.get('on_at'))})"
            if not g.get("protected") and g.get("on_at")
            else ""
        )
        await m.reply(f"🛡 Restrict saving content: {'🟢 ON' if g.get('protected') else '🔴 OFF'}{extra}")

    @app.on_message(
        grp
        & filters.command([
            "ban", "unban", "kick", "mute", "unmute", "warn", "unwarn",
            "pin", "unpin", "del", "purge", "lock", "unlock", "setrules",
        ])
    )
    async def mod(c: Client, m: Message):
        if not m.from_user or not await is_group_admin(c, m.chat.id, m.from_user.id):
            return await m.reply("⛔ Admins only.")
        cmd = m.command[0].split("@")[0].lower()
        try:
            if cmd == "lock":
                await c.set_chat_permissions(m.chat.id, LOCKED)
                return await m.reply("🔒 Group locked.")
            if cmd == "unlock":
                await c.set_chat_permissions(m.chat.id, OPEN)
                return await m.reply("🔓 Group unlocked.")
            if cmd == "setrules":
                text = m.text.split(None, 1)[1].strip() if len(m.command) > 1 else ""
                if not text:
                    return await m.reply("Usage: <code>/setrules Your group rules here</code>")
                # Do NOT set active=True here so unregistered groups don't leak into the worker panel
                await db.groups.update_one(
                    {"chat_id": m.chat.id},
                    {"$set": {"rules": text, "title": m.chat.title or str(m.chat.id)}, "$setOnInsert": {"active": False}},
                    upsert=True,
                )
                return await m.reply("📜 Rules saved.")
            if cmd == "pin":
                if not m.reply_to_message:
                    return await m.reply("↩️ Reply to the message you want to pin.")
                await m.reply_to_message.pin()
                return
            if cmd == "unpin":
                if m.reply_to_message:
                    await m.reply_to_message.unpin()
                else:
                    await c.unpin_all_chat_messages(m.chat.id)
                return await m.reply("📌 Unpinned.")
            if cmd == "del":
                if not m.reply_to_message:
                    return await m.reply("↩️ Reply to the message you want to delete.")
                await m.reply_to_message.delete()
                await m.delete()
                return
            if cmd == "purge":
                if not m.reply_to_message:
                    return await m.reply("↩️ Reply to the first message to purge from.")
                total = m.id - m.reply_to_message.id + 1
                if total > MAX_PURGE:
                    return await m.reply(f"❌ Too many messages ({total}). Max {MAX_PURGE} per /purge.")
                ids = list(range(m.reply_to_message.id, m.id + 1))
                for i in range(0, len(ids), 100):
                    try:
                        await c.delete_messages(m.chat.id, ids[i:i + 100])
                    except FloodWait as fw:
                        await asyncio.sleep(fw.value + 1)
                        await c.delete_messages(m.chat.id, ids[i:i + 100])
                    if i + 100 < len(ids):
                        await asyncio.sleep(0.3)
                return

            u, extra_args = await resolve_target(c, m)
            if not u:
                return await m.reply("↩️ Reply to a user's message or pass their @username / user ID.")

            me = c.me or await c.get_me()
            if cmd in ("ban", "kick", "mute", "warn"):
                if u.id == me.id:
                    return await m.reply("❌ I cannot perform that action on myself.")
                if await is_group_admin(c, m.chat.id, u.id):
                    return await m.reply("❌ Cannot target a group admin.")

            if cmd == "ban":
                await c.ban_chat_member(m.chat.id, u.id)
                return await m.reply(f"🔨 Banned {u.mention}.")
            if cmd == "unban":
                await c.unban_chat_member(m.chat.id, u.id)
                return await m.reply(f"✅ Unbanned {u.mention}.")
            if cmd == "kick":
                await c.ban_chat_member(m.chat.id, u.id)
                await c.unban_chat_member(m.chat.id, u.id)
                return await m.reply(f"👢 Kicked {u.mention}.")
            if cmd == "mute":
                mins = int(extra_args[0]) if extra_args and extra_args[0].isdigit() else 0
                until = db.now() + timedelta(minutes=mins) if mins > 0 else None
                kw = {"until_date": until} if until else {}
                await c.restrict_chat_member(m.chat.id, u.id, LOCKED, **kw)
                return await m.reply(f"🔇 Muted {u.mention}" + (f" for {mins} min." if mins > 0 else "."))
            if cmd == "unmute":
                await c.restrict_chat_member(m.chat.id, u.id, OPEN)
                return await m.reply(f"🔊 Unmuted {u.mention}.")
            if cmd == "warn":
                from pymongo import ReturnDocument
                st = await db.get_settings()
                w = await db.warns.find_one_and_update(
                    {"chat_id": m.chat.id, "user_id": u.id},
                    {"$inc": {"count": 1}},
                    upsert=True,
                    return_document=ReturnDocument.AFTER,
                )
                if w["count"] >= st["warn_limit"]:
                    await c.ban_chat_member(m.chat.id, u.id)
                    await db.warns.delete_one({"_id": w["_id"]})
                    return await m.reply(f"🔨 {u.mention} reached {st['warn_limit']} warns and was banned.")
                return await m.reply(f"⚠️ {u.mention} warned ({w['count']}/{st['warn_limit']}).")
            if cmd == "unwarn":
                await db.warns.delete_one({"chat_id": m.chat.id, "user_id": u.id})
                return await m.reply(f"✅ Warns cleared for {u.mention}.")
        except Exception as e:
            await m.reply(f"❌ {utils.esc(e)}")

    @app.on_message(grp & filters.command("rules"))
    async def rules(_, m: Message):
        g = await db.groups.find_one({"chat_id": m.chat.id})
        text = (g or {}).get("rules")
        await m.reply(utils.esc(text) if text else "No rules set.")

    @app.on_message(grp & filters.new_chat_members)
    async def welcome(c: Client, m: Message):
        me = c.me or await c.get_me()
        for u in m.new_chat_members:
            if u.id == me.id:
                return await m.reply(
                    "👋 Thanks for adding me! Make me admin (with 'Change group info' and 'Add new admins'), then send /register."
                )
        st = await db.get_settings()
        if st["welcome_enabled"]:
            chat_title = utils.esc(m.chat.title or "")
            tmpl = utils.esc(st["welcome_text"])
            for u in m.new_chat_members:
                msg_text = tmpl.replace("{mention}", u.mention).replace("{chat}", chat_title)
                await m.reply(msg_text)
