"""Group management commands."""
from datetime import timedelta
from pyrogram import Client, filters, enums
from pyrogram.types import Message, ChatPermissions
from . import db, utils

LOCKED = ChatPermissions(can_send_messages=False)
OPEN = ChatPermissions(can_send_messages=True, can_send_media_messages=True, can_send_other_messages=True,
                       can_add_web_page_previews=True, can_send_polls=True, can_invite_users=True)


async def is_group_admin(client, chat_id, user_id):
    if await utils.is_admin(user_id):
        return True
    try:
        mem = await client.get_chat_member(chat_id, user_id)
        return mem.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER)
    except Exception:
        return False


def target(m: Message):
    if m.reply_to_message and m.reply_to_message.from_user:
        return m.reply_to_message.from_user
    return None


def register(app: Client):
    grp = filters.group

    @app.on_message(grp & filters.command("register"))
    async def reg(c, m: Message):
        if not m.from_user or not await is_group_admin(c, m.chat.id, m.from_user.id):
            return
        await db.groups.update_one({"chat_id": m.chat.id},
                                   {"$set": {"title": m.chat.title, "active": True},
                                    "$setOnInsert": {"protected": bool(m.chat.has_protected_content)}},
                                   upsert=True)
        from . import userbot
        ok, err = await userbot.ensure_in_group(c, m.chat.id)
        note = "Helper account added as admin ✅" if ok else f"Helper account: {err}"
        await m.reply("✅ Group registered. Authorised workers can now control 'Restrict saving content' from my DM.\n" + note)

    @app.on_message(grp & filters.command("status"))
    async def status(_, m: Message):
        g = await db.groups.find_one({"chat_id": m.chat.id})
        if not g:
            return await m.reply("Not registered. Admin: /register")
        extra = f" (auto-ON in {utils.fmt_left(g.get('on_at'))})" if not g.get("protected") and g.get("on_at") else ""
        await m.reply(f"🛡 Restrict saving content: {'🟢 ON' if g.get('protected') else '🔴 OFF'}{extra}")

    @app.on_message(grp & filters.command(["ban", "unban", "kick", "mute", "unmute", "warn", "unwarn",
                                           "pin", "unpin", "del", "purge", "lock", "unlock", "setrules"]))
    async def mod(c: Client, m: Message):
        if not m.from_user or not await is_group_admin(c, m.chat.id, m.from_user.id):
            return await m.reply("⛔ Admins only.")
        cmd = m.command[0].split("@")[0]
        u = target(m)
        try:
            if cmd == "lock":
                await c.set_chat_permissions(m.chat.id, LOCKED); return await m.reply("🔒 Group locked.")
            if cmd == "unlock":
                await c.set_chat_permissions(m.chat.id, OPEN); return await m.reply("🔓 Group unlocked.")
            if cmd == "setrules":
                text = m.text.split(None, 1)[1] if len(m.command) > 1 else ""
                await db.groups.update_one({"chat_id": m.chat.id}, {"$set": {"rules": text}}, upsert=True)
                return await m.reply("📜 Rules saved.")
            if cmd == "pin" and m.reply_to_message:
                await m.reply_to_message.pin(); return
            if cmd == "unpin":
                await c.unpin_all_chat_messages(m.chat.id) if not m.reply_to_message else await m.reply_to_message.unpin()
                return await m.reply("📌 Unpinned.")
            if cmd == "del" and m.reply_to_message:
                await m.reply_to_message.delete(); await m.delete(); return
            if cmd == "purge" and m.reply_to_message:
                ids = list(range(m.reply_to_message.id, m.id + 1))
                for i in range(0, len(ids), 100):
                    await c.delete_messages(m.chat.id, ids[i:i + 100])
                return
            if not u:
                return await m.reply("↩️ Reply to a user's message.")
            if cmd == "ban":
                await c.ban_chat_member(m.chat.id, u.id); return await m.reply(f"🔨 Banned {u.mention}.")
            if cmd == "unban":
                await c.unban_chat_member(m.chat.id, u.id); return await m.reply(f"✅ Unbanned {u.mention}.")
            if cmd == "kick":
                await c.ban_chat_member(m.chat.id, u.id); await c.unban_chat_member(m.chat.id, u.id)
                return await m.reply(f"👢 Kicked {u.mention}.")
            if cmd == "mute":
                mins = int(m.command[1]) if len(m.command) > 1 and m.command[1].isdigit() else 0
                until = db.now() + timedelta(minutes=mins) if mins else None
                kw = {"until_date": until} if until else {}
                await c.restrict_chat_member(m.chat.id, u.id, LOCKED, **kw)
                return await m.reply(f"🔇 Muted {u.mention}" + (f" for {mins} min." if mins else "."))
            if cmd == "unmute":
                await c.restrict_chat_member(m.chat.id, u.id, OPEN); return await m.reply(f"🔊 Unmuted {u.mention}.")
            if cmd == "warn":
                st = await db.get_settings()
                w = await db.warns.find_one_and_update({"chat_id": m.chat.id, "user_id": u.id},
                                                       {"$inc": {"count": 1}}, upsert=True, return_document=True)
                if w["count"] >= st["warn_limit"]:
                    await c.ban_chat_member(m.chat.id, u.id)
                    await db.warns.delete_one({"_id": w["_id"]})
                    return await m.reply(f"🔨 {u.mention} reached {st['warn_limit']} warns and was banned.")
                return await m.reply(f"⚠️ {u.mention} warned ({w['count']}/{st['warn_limit']}).")
            if cmd == "unwarn":
                await db.warns.delete_one({"chat_id": m.chat.id, "user_id": u.id})
                return await m.reply(f"✅ Warns cleared for {u.mention}.")
        except Exception as e:
            await m.reply(f"❌ {e}")

    @app.on_message(grp & filters.command("rules"))
    async def rules(_, m: Message):
        g = await db.groups.find_one({"chat_id": m.chat.id})
        await m.reply((g or {}).get("rules") or "No rules set.")

    @app.on_message(grp & filters.new_chat_members)
    async def welcome(c, m: Message):
        me = await c.get_me()
        for u in m.new_chat_members:
            if u.id == me.id:
                return await m.reply("👋 Thanks for adding me! Make me admin (with 'Change group info'), then send /register.")
        st = await db.get_settings()
        if st["welcome_enabled"]:
            for u in m.new_chat_members:
                await m.reply(st["welcome_text"].replace("{mention}", u.mention).replace("{chat}", m.chat.title or ""))
