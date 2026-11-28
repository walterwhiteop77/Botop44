"""Admin panel – manage workers, admins, groups and settings from inside the bot."""
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery
from pymongo.errors import DuplicateKeyError
from . import config, db, utils, protect, keyboards as kb
from .handlers_private import STATE, CI

from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B

NUM_KEYS = {
    "auto_on_minutes": (0, 1440),
    "daily_limit": (1, 100),
    "session_minutes": (1, 1440),
    "warn_limit": (1, 20),
}
URL_KEYS = {"amazon_guide_url", "gpay_guide_url"}
CONTENT_KEYS = {
    "start_text",
    "help_text",
    "buy_text",
    "payment_info_text",
    "amazon_guide_url",
    "gpay_guide_url",
    "support_welcome_text",
}
LABELS = {
    "auto_on_minutes": "Auto-ON minutes after OFF (0 = disabled)",
    "daily_limit": "Daily unlock limit per worker",
    "session_minutes": "Login session minutes",
    "warn_limit": "Warns before ban",
    "welcome_text": "Group Welcome text ({mention}, {chat} allowed)",
    "start_text": "Bot /start Welcome text (supports {mention} and HTML)",
    "help_text": "Bot /help text (supports HTML)",
    "buy_text": "Buy Subscription (MBBS Years) header text",
    "payment_info_text": "Submit Redeem Code page instructions",
    "amazon_guide_url": "Amazon Gift Card — 'How to Buy' button link (https://... or 'clear')",
    "gpay_guide_url": "Google Play Recharge Code — 'How to Buy' button link (https://... or 'clear')",
    "support_welcome_text": "Talk with Admin (Live Support) welcome text",
}


async def _content_panel_view():
    st = await db.get_settings()
    amzn = (st.get("amazon_guide_url") or "").strip()
    gpay = (st.get("gpay_guide_url") or "").strip()
    amzn_disp = f"<code>{utils.esc(amzn)}</code>" if amzn else "<i>Not set</i>"
    gpay_disp = f"<code>{utils.esc(gpay)}</code>" if gpay else "<i>Not set</i>"
    courses = [c async for c in db.courses.find({})]
    demo_set = sum(1 for c in courses if (c.get("demo_url") or "").strip().startswith(("http://", "https://")))
    text = (
        "📝 <b>Bot Texts &amp; Inline Links Panel</b>\n\n"
        f"Start Text: <i>{utils.esc(utils.clip(st.get('start_text', ''), 70))}</i>\n"
        f"Buy Menu Text: <i>{utils.esc(utils.clip(st.get('buy_text', ''), 70))}</i>\n"
        f"Submit Code Info: <i>{utils.esc(utils.clip(st.get('payment_info_text', ''), 70))}</i>\n"
        f"🎁 Amazon How-to-Buy Link: {amzn_disp}\n"
        f"💳 Google Play How-to-Buy Link: {gpay_disp}\n"
        f"🎬 Per-Year Demo Links: <b>{demo_set}/{len(courses) or 4}</b> MBBS sections set\n"
        f"Support Welcome: <i>{utils.esc(utils.clip(st.get('support_welcome_text', ''), 70))}</i>\n\n"
        "<i>Tap any item below to customize what users see in Telegram.</i>"
    )
    markup = M([
        [B("✏️ Edit Start Text", callback_data="a:set:start_text"),
         B("✏️ Edit Help Text", callback_data="a:set:help_text")],
        [B("✏️ Edit Buy Header", callback_data="a:set:buy_text"),
         B("✏️ Edit Payment Info", callback_data="a:set:payment_info_text")],
        [B("🎁 Amazon How-to-Buy Link", callback_data="a:set:amazon_guide_url")],
        [B("💳 Google Play How-to-Buy Link", callback_data="a:set:gpay_guide_url")],
        [B("🎬 Set Per-Year Demo Links (1st–4th)", callback_data="p:courses")],
        [B("💬 Edit Support Welcome", callback_data="a:set:support_welcome_text")],
        [B("🔄 Reset Default Texts", callback_data="a:content_reset")],
        [B("⬅️ Admin panel", callback_data="a:home")],
    ])
    return text, markup


async def panel_text() -> str:
    s = await db.get_settings()
    nw = await db.workers.count_documents({})
    ng = await db.groups.count_documents({"active": True})
    ns = await db.subscriptions.count_documents({"status": "active"})
    np = await db.payment_requests.count_documents({"status": "pending"})
    m_plan = await db.plans.find_one({"plan_id": "monthly"}) or {}
    o_plan = await db.plans.find_one({"plan_id": "onetime"}) or {}
    m_price = utils.esc(m_plan.get("price", "₹299"))
    o_price = utils.esc(o_plan.get("price", "₹999"))
    auto_str = f"{s['auto_on_minutes']} min" if s["auto_on_minutes"] > 0 else "Disabled"
    return (
        f"🛡 <b>Admin panel</b>\n\nWorkers: {nw} • Groups: {ng}\n"
        f"💳 Subscribers: {ns} • Pending payments: {np}\n"
        f"💰 Prices: Monthly <b>{m_price}</b> • One-Time <b>{o_price}</b>\n"
        f"⏱ Auto-ON after: {auto_str}\n🔢 Daily unlock limit: {s['daily_limit']}\n"
        f"⌛ Session: {s['session_minutes']} min\n⚠️ Warn limit: {s['warn_limit']}\n"
        f"👋 Welcome: {'ON' if s['welcome_enabled'] else 'OFF'}"
    )


async def _workers_view():
    items = []
    async for w in db.workers.find().sort("login_id", 1):
        used = await utils.used_today(w["login_id"])
        items.append((w, used))
    text = "👷 <b>Workers</b> (tap to manage):" if items else "👷 <b>Workers</b>\n\nNo workers added yet."
    return text, kb.admin_workers_kb(items)


async def _worker_detail_view(lid: str):
    w = await db.workers.find_one({"login_id": lid}, collation=CI)
    if not w:
        return None, None
    used = await utils.used_today(w["login_id"])
    st = await db.get_settings()
    name = utils.esc(w.get("name") or w["login_id"])
    lid_esc = utils.esc(w["login_id"])
    status = "✅ Active" if w.get("active") else "⛔ Disabled"
    tg_id = w.get("tg_id") or "-"
    text = (
        f"👷 <code>{lid_esc}</code> — {name}\n"
        f"Status: {status}\n"
        f"Today's unlocks: {used}/{st['daily_limit']}\n"
        f"Bound TG ID: <code>{tg_id}</code>"
    )
    return text, kb.admin_worker_detail_kb(w)


async def _groups_view():
    groups = [g async for g in db.groups.find({"active": True}).sort("title", 1)]
    text = (
        "👥 <b>Registered groups</b> (tap to manage):"
        if groups
        else "👥 <b>Groups</b>\n\nNone registered yet. Add the bot as admin in a group and send /register."
    )
    return text, kb.admin_groups_kb(groups)


async def _group_detail_view(cid: int):
    g = await db.groups.find_one({"chat_id": cid, "active": True})
    if not g:
        return None, None
    state = "🟢 ON" if g.get("protected") else "🔴 OFF"
    extra = (
        f"\nAuto-ON in: {utils.fmt_left(g.get('on_at'))}"
        if not g.get("protected") and g.get("on_at")
        else ""
    )
    text = (
        f"👥 <b>{utils.esc(g.get('title') or cid)}</b>\n"
        f"Chat ID: <code>{cid}</code>\n"
        f"Restrict saving content: {state}{extra}"
    )
    return text, kb.admin_group_detail_kb(g)


async def _admins_view(viewer_id: int):
    can_manage = utils.is_owner(viewer_id)
    owners = sorted(config.OWNER_IDS)
    admin_ids = sorted([a["user_id"] async for a in db.admins.find() if a["user_id"] not in config.OWNER_IDS])
    owner_line = ", ".join(f"<code>{o}</code>" for o in owners) or "none"
    admin_line = ", ".join(f"<code>{a}</code>" for a in admin_ids) or "none"
    hint = (
        "\n\nSend a numeric Telegram user ID to add as admin, or tap a button below to remove."
        if can_manage
        else "\n\nOnly bot owners can add or remove admins."
    )
    text = f"🛡 <b>Admins</b>\n\nOwners: {owner_line}\nAdmins: {admin_line}{hint}"
    return text, kb.admin_admins_kb(admin_ids, can_manage)


async def _logs_view():
    lines = []
    async for l in db.logs.find().sort("at", -1).limit(15):
        at = l["at"].strftime("%m-%d %H:%M") if l.get("at") else "--"
        parts = [at, str(l.get("action") or "")]
        if l.get("login_id"):
            parts.append(str(l["login_id"]))
        if l.get("chat_id"):
            parts.append(str(l["chat_id"]))
        if l.get("extra"):
            parts.append(str(l["extra"]))
        lines.append(utils.esc(" ".join(parts)))
    body = "\n".join(lines) or "empty"
    return f"📜 <b>Last logs (UTC):</b>\n<code>{body}</code>", kb.admin_logs_kb()


async def add_worker(login_id: str, secret: str, name: str, by: int) -> bool:
    try:
        login_id = login_id.strip()
        if not login_id or not secret:
            return False
        if await db.workers.find_one({"login_id": login_id}, collation=CI):
            return False
        secret_hash = await db.hash_secret_async(secret)
        await db.workers.insert_one({
            "login_id": login_id,
            "secret_hash": secret_hash,
            "name": (name or login_id).strip(),
            "active": True,
            "created_at": db.now(),
            "created_by": by,
        })
        await db.log("worker_add", by, login_id)
        return True
    except DuplicateKeyError:
        return False


async def admin_step(client, m: Message, st: dict):
    uid = m.from_user.id
    if not await utils.is_admin(uid):
        STATE.pop(uid, None)
        return
    step = st["step"]
    if step.startswith("ub_"):
        from . import userbot
        return await userbot.step(client, m, st)
    if step.startswith("p_"):
        from . import payments
        return await payments.admin_step(client, m, st)
    if step.startswith("sup_"):
        from . import support
        return await support.admin_step(client, m, st)

    if step == "a_addw":
        parts = m.text.split(maxsplit=2)
        try:
            await m.delete()
        except Exception:
            pass
        if len(parts) < 2:
            return await m.reply(
                "❌ Format: <code>login_id secret [name]</code>\nTry again or tap Cancel.",
                reply_markup=kb.back_admin(cancel=True),
            )
        STATE.pop(uid, None)
        ok = await add_worker(parts[0], parts[1], parts[2] if len(parts) > 2 else "", uid)
        return await m.reply(
            f"✅ Worker <code>{utils.esc(parts[0])}</code> added." if ok else "❌ That Login ID already exists.",
            reply_markup=kb.back_admin(),
        )

    if step.startswith("a_wp:"):
        lid = step.split(":", 1)[1]
        new_secret = m.text.strip()
        try:
            await m.delete()
        except Exception:
            pass
        if not new_secret:
            return await m.reply("❌ Secret cannot be empty.", reply_markup=kb.back_admin(cancel=True))
        STATE.pop(uid, None)
        hashed = await db.hash_secret_async(new_secret)
        res = await db.workers.update_one({"login_id": lid}, {"$set": {"secret_hash": hashed}}, collation=CI)
        if not res.matched_count:
            return await m.reply("❌ Worker not found.", reply_markup=kb.back_admin())
        await db.sessions.delete_many({"login_id": lid})
        await db.log("worker_secret", uid, lid)
        t, k = await _worker_detail_view(lid)
        return await m.reply(f"✅ Secret updated for <code>{utils.esc(lid)}</code>.\n\n" + (t or ""), reply_markup=k or kb.back_admin())

    if step.startswith("a_wb:"):
        lid = step.split(":", 1)[1]
        raw = m.text.strip()
        if not raw.isdigit() or int(raw) <= 0:
            return await m.reply(
                "❌ Send a valid positive Telegram user ID, or tap Cancel.",
                reply_markup=kb.back_admin(cancel=True),
            )
        STATE.pop(uid, None)
        tg_id = int(raw)
        res = await db.workers.update_one({"login_id": lid}, {"$set": {"tg_id": tg_id}}, collation=CI)
        if not res.matched_count:
            return await m.reply("❌ Worker not found.", reply_markup=kb.back_admin())
        await db.sessions.delete_many({"login_id": lid, "user_id": {"$ne": tg_id}})
        await db.log("worker_bind", uid, lid, extra=tg_id)
        t, k = await _worker_detail_view(lid)
        return await m.reply(f"🔗 Bound <code>{utils.esc(lid)}</code> to <code>{tg_id}</code>.\n\n" + (t or ""), reply_markup=k or kb.back_admin())

    if step.startswith("a_set:"):
        key = step.split(":", 1)[1]
        if key not in LABELS:
            STATE.pop(uid, None)
            return await m.reply("❌ Unknown setting.", reply_markup=kb.back_admin())
        back_cb = "a:content" if key in CONTENT_KEYS else "a:home"
        if key in NUM_KEYS:
            lo, hi = NUM_KEYS[key]
            raw = m.text.strip()
            if not raw.isdigit() or not lo <= int(raw) <= hi:
                return await m.reply(
                    f"❌ Send a number between {lo} and {hi}, or tap Cancel.",
                    reply_markup=kb.cancel_kb(back_cb),
                )
            val = int(raw)
        elif key in URL_KEYS:
            raw = m.text.strip()
            if raw.lower() in ("clear", "none", "off", "-"):
                val = ""
            elif raw.startswith(("http://", "https://")) and " " not in raw:
                val = raw
            else:
                return await m.reply(
                    "❌ Send a valid URL starting with <code>https://</code> (or send <code>clear</code> to remove it).",
                    reply_markup=kb.cancel_kb(back_cb),
                )
        else:
            val = m.text
        STATE.pop(uid, None)
        await db.set_setting(key, val)
        await db.log("setting", uid, extra={key: str(val)[:80]})
        if key in CONTENT_KEYS:
            t, k = await _content_panel_view()
            disp = utils.esc(val) if val else "(cleared)"
            return await m.reply(f"✅ <b>{LABELS[key]}</b> updated to:\n<code>{disp}</code>\n\n" + t, reply_markup=k)
        return await m.reply(
            f"✅ {LABELS[key]} set to:\n<code>{utils.esc(val)}</code>",
            reply_markup=kb.back_admin(),
        )

    if step == "a_addadmin":
        STATE.pop(uid, None)
        if not utils.is_owner(uid):
            return await m.reply("⛔ Only bot owners can add admins.", reply_markup=kb.back_admin())
        raw = m.text.strip()
        if not raw.isdigit() or int(raw) <= 0:
            return await m.reply("❌ Send a valid positive numeric Telegram user ID.", reply_markup=kb.back_admin())
        new_aid = int(raw)
        await db.admins.update_one({"user_id": new_aid}, {"$set": {"user_id": new_aid}}, upsert=True)
        await db.log("admin_add", uid, extra=new_aid)
        t, k = await _admins_view(uid)
        return await m.reply(f"✅ Admin <code>{new_aid}</code> added.\n\n" + t, reply_markup=k)


def register(app: Client):

    async def guard(uid: int) -> bool:
        return await utils.is_admin(uid)

    @app.on_message(filters.private & filters.command("admin"))
    async def admin(_, m: Message):
        if not await guard(m.from_user.id):
            return await m.reply("⛔ Admins only.")
        STATE.pop(m.from_user.id, None)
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
            return await m.reply("Usage: <code>/addworker login_id secret [name]</code>")
        ok = await add_worker(m.command[1], m.command[2], " ".join(m.command[3:]), m.from_user.id)
        await m.reply(f"✅ Worker <code>{utils.esc(m.command[1])}</code> added." if ok else "❌ Login ID already exists.")

    @app.on_message(filters.private & filters.command("delworker"))
    async def delworker(_, m: Message):
        if not await guard(m.from_user.id):
            return
        if len(m.command) < 2:
            return await m.reply("Usage: <code>/delworker login_id</code>")
        w = await db.workers.find_one({"login_id": m.command[1]}, collation=CI)
        if not w:
            return await m.reply("❌ Worker not found.")
        await db.workers.delete_one({"_id": w["_id"]})
        await db.sessions.delete_many({"login_id": w["login_id"]})
        await db.log("worker_del", m.from_user.id, w["login_id"])
        await m.reply(f"🗑 Deleted <code>{utils.esc(w['login_id'])}</code>.")

    @app.on_message(filters.private & filters.command("bindworker"))
    async def bind(_, m: Message):
        """/bindworker login_id tg_user_id  – worker can only log in from that Telegram account"""
        if not await guard(m.from_user.id):
            return
        if len(m.command) < 3 or not m.command[2].isdigit() or int(m.command[2]) <= 0:
            return await m.reply("Usage: <code>/bindworker login_id tg_user_id</code>")
        w = await db.workers.find_one({"login_id": m.command[1]}, collation=CI)
        if not w:
            return await m.reply("❌ Worker not found.")
        tg_id = int(m.command[2])
        await db.workers.update_one({"_id": w["_id"]}, {"$set": {"tg_id": tg_id}})
        await db.sessions.delete_many({"login_id": w["login_id"], "user_id": {"$ne": tg_id}})
        await db.log("worker_bind", m.from_user.id, w["login_id"], extra=tg_id)
        await m.reply(f"🔗 Bound <code>{utils.esc(w['login_id'])}</code> to <code>{tg_id}</code>.")

    @app.on_message(filters.private & filters.command("workers"))
    async def list_workers(_, m: Message):
        if not await guard(m.from_user.id):
            return
        lines = []
        async for w in db.workers.find().sort("login_id", 1):
            used = await utils.used_today(w["login_id"])
            lines.append(
                f"• <code>{utils.esc(w['login_id'])}</code> {utils.esc(w.get('name', ''))} "
                f"{'✅' if w.get('active') else '⛔'} used {used}"
            )
        await m.reply("\n".join(lines) or "No workers.")

    @app.on_message(filters.private & filters.command(["addadmin", "deladmin"]))
    async def admins_cmd(_, m: Message):
        if not utils.is_owner(m.from_user.id):
            return await m.reply("⛔ Only the owner can manage admins.")
        if len(m.command) < 2 or not m.command[1].isdigit() or int(m.command[1]) <= 0:
            return await m.reply("Usage: <code>/addadmin user_id</code> or <code>/deladmin user_id</code>")
        target_uid = int(m.command[1])
        cmd = m.command[0].lower()
        if cmd == "addadmin":
            await db.admins.update_one({"user_id": target_uid}, {"$set": {"user_id": target_uid}}, upsert=True)
            await db.log("admin_add", m.from_user.id, extra=target_uid)
            await m.reply(f"✅ Admin <code>{target_uid}</code> added.")
        else:
            await db.admins.delete_one({"user_id": target_uid})
            await db.log("admin_del", m.from_user.id, extra=target_uid)
            await m.reply(f"🗑 Admin <code>{target_uid}</code> removed.")

    @app.on_callback_query(filters.regex(r"^a:"))
    async def cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await guard(uid):
            return await utils.safe_answer(q, "Admins only", show_alert=True)
        data = q.data[2:]

        if data == "home":
            STATE.pop(uid, None)
            from . import userbot
            await userbot.cancel_pending(uid)
            await utils.safe_answer(q)
            return await utils.safe_edit(q.message, await panel_text(), reply_markup=kb.admin_kb())

        if data == "addw":
            STATE[uid] = {"step": "a_addw"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                "➕ Send: <code>login_id secret [name]</code>\n(Your message will be deleted.)",
                reply_markup=kb.back_admin(cancel=True),
            )

        if data == "content":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _content_panel_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "content_reset":
            for k_name in CONTENT_KEYS:
                await db.set_setting(k_name, config.DEFAULT_SETTINGS[k_name])
            await db.log("setting", uid, extra="content_reset")
            await utils.safe_answer(q, "Restored default bot texts", show_alert=True)
            t, k = await _content_panel_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("set:"):
            key = data[4:]
            if key not in LABELS:
                return await utils.safe_answer(q, "Unknown setting", show_alert=True)
            STATE[uid] = {"step": f"a_set:{key}"}
            cur = (await db.get_settings()).get(key, "")
            cancel_cb = "a:content" if key in CONTENT_KEYS else "a:home"
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"✏️ <b>{LABELS[key]}</b>\nCurrent:\n<code>{utils.esc(cur) or '(not set)'}</code>\n\nSend the new value below.",
                reply_markup=kb.cancel_kb(cancel_cb),
            )

        if data == "welcome_toggle":
            s = await db.get_settings()
            new_val = not s["welcome_enabled"]
            await db.set_setting("welcome_enabled", new_val)
            await db.log("setting", uid, extra={"welcome_enabled": new_val})
            await utils.safe_answer(q, f"Welcome messages {'ON' if new_val else 'OFF'}")
            return await utils.safe_edit(q.message, await panel_text(), reply_markup=kb.admin_kb())

        if data == "resetusage":
            await db.usage.delete_many({"day": db.today()})
            await db.log("usage_reset_all", uid)
            return await utils.safe_answer(q, "Today's usage reset for all workers.", show_alert=True)

        if data == "workers":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _workers_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("w:"):
            lid = data[2:]
            t, k = await _worker_detail_view(lid)
            if not t:
                return await utils.safe_answer(q, "Worker not found", show_alert=True)
            await utils.safe_answer(q)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("wb:"):
            lid = data[3:]
            w = await db.workers.find_one({"login_id": lid}, collation=CI)
            if not w:
                return await utils.safe_answer(q, "Worker not found", show_alert=True)
            STATE[uid] = {"step": f"a_wb:{w['login_id']}"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"🔗 Send the Telegram user ID to bind to <code>{utils.esc(w['login_id'])}</code>.",
                reply_markup=kb.back_admin(cancel=True),
            )

        if data.startswith("wub:"):
            lid = data[4:]
            w = await db.workers.find_one({"login_id": lid}, collation=CI)
            if not w:
                return await utils.safe_answer(q, "Worker not found", show_alert=True)
            await db.workers.update_one({"_id": w["_id"]}, {"$unset": {"tg_id": ""}})
            await db.log("worker_unbind", uid, w["login_id"])
            await utils.safe_answer(q, "Telegram ID unbound")
            t, k = await _worker_detail_view(w["login_id"])
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("wp:"):
            lid = data[3:]
            w = await db.workers.find_one({"login_id": lid}, collation=CI)
            if not w:
                return await utils.safe_answer(q, "Worker not found", show_alert=True)
            STATE[uid] = {"step": f"a_wp:{w['login_id']}"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"🔑 Send the new secret key for <code>{utils.esc(w['login_id'])}</code>.\n(Your message will be deleted.)",
                reply_markup=kb.back_admin(cancel=True),
            )

        if data.startswith(("wt:", "wr:", "wd:")):
            op, lid = data[:2], data[3:]
            w = await db.workers.find_one({"login_id": lid}, collation=CI)
            if not w:
                await utils.safe_answer(q, "Worker not found", show_alert=True)
                t, k = await _workers_view()
                return await utils.safe_edit(q.message, t, reply_markup=k)

            real_lid = w["login_id"]
            if op == "wt":
                new_active = not bool(w.get("active"))
                await db.workers.update_one({"_id": w["_id"]}, {"$set": {"active": new_active}})
                if not new_active:
                    await db.sessions.delete_many({"login_id": real_lid})
                await db.log("worker_toggle", uid, real_lid, extra=new_active)
                await utils.safe_answer(q, "Worker enabled" if new_active else "Worker disabled")
                t, k = await _worker_detail_view(real_lid)
                return await utils.safe_edit(q.message, t, reply_markup=k)
            elif op == "wr":
                await db.usage.delete_one({"login_id": real_lid, "day": db.today()})
                await db.log("worker_reset", uid, real_lid)
                await utils.safe_answer(q, "Today's usage reset")
                t, k = await _worker_detail_view(real_lid)
                return await utils.safe_edit(q.message, t, reply_markup=k)
            else:
                await db.workers.delete_one({"_id": w["_id"]})
                await db.sessions.delete_many({"login_id": real_lid})
                await db.log("worker_del", uid, real_lid)
                await utils.safe_answer(q, f"Deleted {real_lid}")
                t, k = await _workers_view()
                return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "groups":
            await utils.safe_answer(q)
            t, k = await _groups_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("g:"):
            cid = int(data[2:])
            await utils.safe_answer(q, "Synced")
            await protect.sync_status(cid)
            t, k = await _group_detail_view(cid)
            if not t:
                t, k = await _groups_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith(("gon:", "goff:")):
            action, cid_s = data.split(":", 1)
            cid = int(cid_s)
            await utils.safe_answer(q, "Working…")
            async with protect.get_lock(cid):
                if action == "gon":
                    ok, err = await protect.turn_on(cid, uid, "admin")
                else:
                    ok, err = await protect.turn_off(cid, uid, "admin", reason="admin")
            t, k = await _group_detail_view(cid)
            if not t:
                t, k = await _groups_view()
            elif not ok:
                t += f"\n\n❌ {utils.esc(err)}"
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("gprom:"):
            cid = int(data[6:])
            await utils.safe_answer(q, "Promoting helper…")
            from . import userbot
            ok, err = await userbot.ensure_in_group(app, cid)
            t, k = await _group_detail_view(cid)
            if not t:
                t, k = await _groups_view()
            else:
                t += "\n\n✅ Helper is admin in this group." if ok else f"\n\n❌ {utils.esc(err)}"
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("gdel:"):
            cid = int(data[5:])
            await db.groups.update_one({"chat_id": cid}, {"$set": {"active": False, "on_at": None}})
            await db.log("group_remove", uid, chat_id=cid)
            await utils.safe_answer(q, "Group removed from panel")
            t, k = await _groups_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "logs":
            await utils.safe_answer(q, "Logs refreshed")
            t, k = await _logs_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "admins":
            if utils.is_owner(uid):
                STATE[uid] = {"step": "a_addadmin"}
            await utils.safe_answer(q)
            t, k = await _admins_view(uid)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("deladmin:"):
            if not utils.is_owner(uid):
                return await utils.safe_answer(q, "⛔ Only bot owners can remove admins.", show_alert=True)
            aid = int(data[9:])
            await db.admins.delete_one({"user_id": aid})
            await db.log("admin_del", uid, extra=aid)
            await utils.safe_answer(q, f"Removed admin {aid}")
            t, k = await _admins_view(uid)
            return await utils.safe_edit(q.message, t, reply_markup=k)
