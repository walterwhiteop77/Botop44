"""Payment & MBBS Subscription system (Amazon Gift Card + Google Play Recharge Code).

User flow:
1. Buy Subscription (/buy) -> 4 MBBS Year inline buttons (MBBS 1st Year .. 4th Year), each toggleable ON/OFF by admin
2. Select MBBS Year -> 3 inline buttons:
   - Demo (admin-configurable Demo URL or preview)
   - Buy (choose Monthly / One-Time plan with admin-set prices)
   - Choose Payment Method (Amazon Gift Card or Google Play Recharge Code)
3. Submit Code page -> includes admin-configurable 'How to Get a Gift Card / Redeem Code' inline link button
4. Bot posts verification card to Admin Review Channel -> Admin taps Verify ->
   Bot creates single-user (member_limit=1) join link & tracks Monthly expiry vs One-Time lifetime.
5. Background expiry analyzer reminds monthly members 24h before expiry and auto-removes expired members
   (skipping One-Time lifetime members). Paid members get regular member access only (no worker controls).
"""
import logging
import re
import secrets
from datetime import timedelta
from pyrogram import Client, filters, enums
from pyrogram.types import Message, CallbackQuery
from pyrogram.types import InlineKeyboardMarkup as M, InlineKeyboardButton as B
from . import config, db, utils, keyboards as kb
from .handlers_private import STATE

log = logging.getLogger("payments")

METHODS = {
    "amazon": "Amazon Gift Card",
    "gpay": "Google Play Recharge Code",
}

CORE_PLANS = ("monthly", "onetime")
YEAR_ICONS = {"mbbs1": "📘", "mbbs2": "📗", "mbbs3": "📙", "mbbs4": "📕"}


def _norm_code(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", (raw or "").upper())


def _is_valid_url(url: str | None) -> bool:
    u = (url or "").strip()
    return u.startswith(("http://", "https://")) and " " not in u


def _is_onetime(doc: dict | None) -> bool:
    if not doc:
        return False
    return bool(doc.get("is_lifetime") or doc.get("kind") == "onetime" or int(doc.get("days") or 0) <= 0)


def _dur_label(days: int) -> str:
    return "One-Time (Lifetime)" if int(days or 0) <= 0 else f"{int(days)} days"


def _short_dur(days: int) -> str:
    return "One-Time" if int(days or 0) <= 0 else f"{int(days)}d"


def _normalize_price(raw: str) -> str | None:
    cleaned = " ".join((raw or "").strip().split())
    if not cleaned or len(cleaned) > 24:
        return None
    if re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        return f"₹{cleaned}"
    return cleaned


def fmt_remaining(expires_at, is_lifetime: bool = False) -> str:
    if is_lifetime:
        return "Lifetime"
    exp = db.ensure_utc(expires_at)
    if not exp:
        return "Lifetime"
    secs = int((exp - db.now()).total_seconds())
    if secs <= 0:
        return "Expired"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{max(mins, 1)}m"


async def _sorted_active_plans() -> list[dict]:
    plans = [p async for p in db.plans.find({"active": True})]

    def _sort_key(p: dict):
        pid = p.get("plan_id", "")
        if pid == "monthly":
            return (0, int(p.get("days") or 30))
        if pid == "onetime":
            return (1, 0)
        d = int(p.get("days") or 0)
        return (2 if d > 0 else 3, d)

    plans.sort(key=_sort_key)
    return plans


async def _sorted_courses(enabled_only: bool = False) -> list[dict]:
    q = {"enabled": True} if enabled_only else {}
    items = [c async for c in db.courses.find(q)]
    items.sort(key=lambda c: int(c.get("order") or 99))
    return items


async def _resolve_course_group(course: dict) -> dict | None:
    """Resolve target group bound to this MBBS year, falling back to first active registered group."""
    cid = int(course.get("chat_id") or 0)
    if cid:
        g = await db.groups.find_one({"chat_id": cid, "active": True})
        if g:
            return g
    return await db.groups.find_one({"active": True})


# ---------- inline keyboards ----------
def pay_courses_kb(courses: list[dict]):
    rows = []
    for c in courses:
        cid = c["course_id"]
        icon = YEAR_ICONS.get(cid, "📘")
        rows.append([B(f"{icon} {utils.clip(c['name'], 30)}", callback_data=f"pay:yr:{cid}")])
    rows.append([B("💬 Talk with Admin", callback_data="sup:start"), B("⬅️ Back", callback_data="pay:cancel")])
    return M(rows)


def pay_year_actions_kb(course: dict):
    cid = course["course_id"]
    demo_url = (course.get("demo_url") or "").strip()
    demo_btn = (
        B("🎬 Demo", url=demo_url)
        if _is_valid_url(demo_url)
        else B("🎬 Demo", callback_data=f"pay:demo:{cid}")
    )
    return M([
        [demo_btn],
        [B("💎 Buy", callback_data=f"pay:buy:{cid}")],
        [B("💳 Choose Payment Method", callback_data=f"pay:methods:{cid}")],
        [B("⬅️ Back to MBBS Years", callback_data="pay:start")],
    ])


def pay_plans_kb(course_id: str, plans: list[dict]):
    rows = []
    for p in plans:
        icon = "👑" if _is_onetime(p) else "💎"
        dur = _short_dur(p.get("days", 0))
        rows.append([
            B(
                f"{icon} {utils.clip(p['name'], 22)} ({dur}) — {p['price']}",
                callback_data=f"pay:plan:{course_id}:{p['plan_id']}",
            )
        ])
    rows.append([B("⬅️ Back", callback_data=f"pay:yr:{course_id}")])
    return M(rows)


def pay_methods_kb(course_id: str, plan_id: str, other_plans: list[dict] | None = None):
    rows = [
        [B("🎁 Amazon Gift Card", callback_data=f"pay:meth:{course_id}:{plan_id}:amazon")],
        [B("💳 Google Play Recharge Code", callback_data=f"pay:meth:{course_id}:{plan_id}:gpay")],
    ]
    if other_plans:
        for alt in other_plans:
            rows.append([
                B(
                    f"🔄 Switch to {utils.clip(alt['name'], 20)} ({alt['price']})",
                    callback_data=f"pay:plan:{course_id}:{alt['plan_id']}",
                )
            ])
    rows.append([B("⬅️ Back", callback_data=f"pay:yr:{course_id}")])
    return M(rows)


def _method_guide_url(settings: dict, method: str) -> str:
    key = "amazon_guide_url" if method == "amazon" else "gpay_guide_url"
    return (settings.get(key) or "").strip()


def pay_submit_code_kb(method: str = "amazon", guide_url: str = ""):
    label = (
        "❓ How to Buy Amazon Gift Card"
        if method == "amazon"
        else "❓ How to Buy Google Play Recharge Code"
    )
    guide_btn = (
        B(label, url=guide_url.strip())
        if _is_valid_url(guide_url)
        else B(label, callback_data=f"pay:guide:{method}")
    )
    return M([
        [guide_btn],
        [B("💬 Talk with Admin", callback_data="sup:start")],
        [B("❎ Cancel", callback_data="pay:cancel")],
    ])


def review_card_kb(req_id: str):
    return M([
        [B("✅ Verify & Send Join Link", callback_data=f"payadm:ok:{req_id}")],
        [B("❌ Reject (Invalid Code)", callback_data=f"payadm:no:{req_id}")],
    ])


def approved_card_kb(chat_id: int, user_id: int):
    return M([[B("🚫 Revoke Link & Remove Member", callback_data=f"payadm:revoke:{chat_id}:{user_id}")]])


def pay_admin_kb(auto_remove: bool, pending_count: int, active_subs: int):
    return M([
        [B("💰 Set Prices (Monthly / One-Time)", callback_data="p:pricing")],
        [B("📚 MBBS Years & Demo", callback_data="p:courses")],
        [B("🎁 Amazon Guide Link", callback_data="a:set:amazon_guide_url"),
         B("💳 GPlay Guide Link", callback_data="a:set:gpay_guide_url")],
        [B(f"📥 Pending Requests ({pending_count})", callback_data="p:pending")],
        [B(f"👥 Active Subscribers ({active_subs})", callback_data="p:subs"),
         B("💎 All Plans", callback_data="p:plans")],
        [B("📢 Set Review Channel", callback_data="p:channel"),
         B(f"🤖 Auto-Remove: {'ON' if auto_remove else 'OFF'}", callback_data="p:autoremove")],
        [B("🔄 Refresh", callback_data="p:home"), B("⬅️ Admin panel", callback_data="a:home")],
    ])


# ---------- views ----------
async def _ensure_core_plan(plan_id: str) -> dict:
    doc = await db.plans.find_one({"plan_id": plan_id})
    if doc:
        return doc
    for default_plan in config.DEFAULT_PLANS:
        if default_plan["plan_id"] == plan_id:
            await db.plans.update_one({"plan_id": plan_id}, {"$setOnInsert": dict(default_plan)}, upsert=True)
            return await db.plans.find_one({"plan_id": plan_id}) or dict(default_plan)
    return {"plan_id": plan_id, "name": plan_id.title(), "days": 30, "price": "₹299", "active": True}


async def _courses_admin_view() -> tuple[str, M]:
    courses = await _sorted_courses(enabled_only=False)
    rows = []
    lines = ["📚 <b>MBBS Years &amp; Separate Demo Links</b>\n"]
    for c in courses:
        cid = c["course_id"]
        on = bool(c.get("enabled", True))
        dot = "🟢" if on else "🔴"
        durl = (c.get("demo_url") or "").strip()
        demo_disp = f"<code>{utils.esc(utils.clip(durl, 38))}</code>" if _is_valid_url(durl) else "<i>Not set</i>"
        lines.append(f"• {dot} <b>{utils.esc(c['name'])}</b> — {'Enabled' if on else 'Disabled'}\n  🎬 Demo: {demo_disp}")
        rows.append([
            B(f"{dot} {c['name']}", callback_data=f"p:course:{cid}"),
            B("🎬 Demo Link", callback_data=f"p:cdemo:{cid}"),
            B("OFF" if on else "ON", callback_data=f"p:ctoggle:{cid}"),
        ])
    lines.append(
        "\n<i>Each MBBS section has its own separate Demo link. Tap 🎬 Demo Link next to any year (or use <code>/setdemo 1 https://...</code>) to set it individually.</i>"
    )
    rows.append([B("⬅️ Payments", callback_data="p:home"), B("⬅️ Admin panel", callback_data="a:home")])
    return "\n".join(lines), M(rows)


async def _course_detail_view(course_id: str) -> tuple[str, M] | tuple[None, None]:
    c = await db.courses.find_one({"course_id": course_id})
    if not c:
        return None, None
    on = bool(c.get("enabled", True))
    demo_url = (c.get("demo_url") or "").strip()
    demo_disp = f"<code>{utils.esc(demo_url)}</code>" if _is_valid_url(demo_url) else "<i>Not set for this section</i>"
    gid = int(c.get("chat_id") or 0)
    g = await db.groups.find_one({"chat_id": gid, "active": True}) if gid else None
    grp_disp = f"<b>{utils.esc(g.get('title') or gid)}</b> (<code>{gid}</code>)" if g else "<i>Auto (first registered group)</i>"
    text = (
        f"📚 <b>{utils.esc(c['name'])}</b>\n\n"
        f"Button Status: <b>{'🟢 Enabled' if on else '🔴 Disabled'}</b>\n"
        f"Section Demo Link: {demo_disp}\n"
        f"Target Group: {grp_disp}"
    )
    markup = M([
        [B("🔴 Disable Button" if on else "🟢 Enable Button", callback_data=f"p:ctoggle:{course_id}")],
        [B("🎬 Set Section Demo Link", callback_data=f"p:cdemo:{course_id}"),
         B("👥 Bind Group", callback_data=f"p:cgrp:{course_id}")],
        [B("✏️ Rename Button", callback_data=f"p:cname:{course_id}")],
        [B("⬅️ All MBBS Years", callback_data="p:courses")],
    ])
    return text, markup


async def _pricing_panel_view() -> tuple[str, M]:
    m_plan = await _ensure_core_plan("monthly")
    o_plan = await _ensure_core_plan("onetime")
    m_active = bool(m_plan.get("active", True))
    o_active = bool(o_plan.get("active", True))
    m_days = int(m_plan.get("days") or 30)
    m_price = utils.esc(m_plan.get("price", "₹299"))
    o_price = utils.esc(o_plan.get("price", "₹999"))

    text = (
        "💰 <b>Admin Subscription Price Panel</b>\n\n"
        f"📅 <b>Monthly Subscription</b>\n"
        f"• Price: <b>{m_price}</b>\n"
        f"• Duration: <b>{m_days} days</b> (auto-removes when expired)\n"
        f"• Status: {'🟢 Visible to buyers' if m_active else '🔴 Hidden'}\n\n"
        f"👑 <b>One-Time Subscription</b>\n"
        f"• Price: <b>{o_price}</b>\n"
        f"• Duration: <b>Lifetime (No Expiry)</b>\n"
        f"• Status: {'🟢 Visible to buyers' if o_active else '🔴 Hidden'}\n\n"
        "<i>Tap a button below to update prices or toggle either subscription type. "
        "Tip: You can also use <code>/setprice monthly ₹399</code> or <code>/setprice onetime ₹1299</code>.</i>"
    )
    markup = M([
        [B(f"✏️ Set Monthly Price ({m_plan.get('price', '₹299')})", callback_data="p:price:monthly")],
        [B(f"✏️ Set One-Time Price ({o_plan.get('price', '₹999')})", callback_data="p:price:onetime")],
        [B(f"⏱ Set Monthly Days ({m_days}d)", callback_data="p:days:monthly")],
        [
            B(f"{'🟢' if m_active else '🔴'} Monthly: {'ON' if m_active else 'OFF'}", callback_data="p:toggle:monthly"),
            B(f"{'🟢' if o_active else '🔴'} One-Time: {'ON' if o_active else 'OFF'}", callback_data="p:toggle:onetime"),
        ],
        [B("💎 Extra / Custom Plans", callback_data="p:plans")],
        [B("⬅️ Payments", callback_data="p:home"), B("⬅️ Admin panel", callback_data="a:home")],
    ])
    return text, markup


async def _pay_admin_text() -> tuple[str, M]:
    st = await db.get_settings()
    ch = st.get("payment_channel_id") or 0
    auto_rem = bool(st.get("auto_remove_expired", True))
    pending = await db.payment_requests.count_documents({"status": "pending"})
    active_subs = await db.subscriptions.count_documents({"status": "active"})
    enabled_courses = await db.courses.count_documents({"enabled": True})
    m_plan = await _ensure_core_plan("monthly")
    o_plan = await _ensure_core_plan("onetime")
    ch_str = f"<code>{ch}</code>" if ch else "<i>Not set (falls back to owner DMs)</i>"
    amz_url = st.get("amazon_guide_url") or ""
    gpay_url = st.get("gpay_guide_url") or ""
    amz_str = f"<code>{utils.esc(utils.clip(amz_url, 38))}</code>" if amz_url else "<i>Not set</i>"
    gpay_str = f"<code>{utils.esc(utils.clip(gpay_url, 38))}</code>" if gpay_url else "<i>Not set</i>"
    text = (
        "💳 <b>Payments &amp; Subscriptions</b>\n\n"
        f"Monthly Price: <b>{utils.esc(m_plan.get('price', '₹299'))}</b> ({int(m_plan.get('days') or 30)}d)\n"
        f"One-Time Price: <b>{utils.esc(o_plan.get('price', '₹999'))}</b> (Lifetime)\n"
        f"Enabled MBBS Years: <b>{enabled_courses}/4</b>\n"
        f"Amazon Guide Link: {amz_str}\n"
        f"Google Play Guide Link: {gpay_str}\n"
        f"Review Channel: {ch_str}\n"
        f"Pending Requests: <b>{pending}</b> • Active Members: <b>{active_subs}</b>\n"
        f"Auto-Remove Expired Monthly: <b>{'ON' if auto_rem else 'OFF'}</b>\n\n"
        "<i>Paid users receive a single-use join link as regular members only (no worker access).</i>"
    )
    return text, pay_admin_kb(auto_rem, pending, active_subs)


async def _my_sub_text(user_id: int) -> tuple[str, M]:
    subs = [s async for s in db.subscriptions.find({"user_id": user_id}).sort("started_at", -1)]
    pending = await db.payment_requests.count_documents({"user_id": user_id, "status": "pending"})
    lines = ["📋 <b>Your Membership Status</b>\n"]
    if not subs:
        lines.append("You have no active group memberships yet.")
    else:
        for s in subs:
            g = await db.groups.find_one({"chat_id": s["chat_id"]})
            title = utils.esc((g or {}).get("title") or s.get("chat_title") or s["chat_id"])
            course_str = f" ({utils.esc(s['course_name'])})" if s.get("course_name") else ""
            is_life = bool(s.get("is_lifetime") or s.get("expires_at") is None)
            exp = db.ensure_utc(s.get("expires_at"))
            exp_str = exp.strftime("%Y-%m-%d %H:%M UTC") if exp else "Never"
            if s.get("status") == "active" and is_life:
                lines.append(
                    f"• <b>{title}</b>{course_str} — 🟢 Active (One-Time Lifetime)\n"
                    f"  Plan: {utils.esc(s.get('plan_name', 'One-Time Subscription'))} | Expires: <b>Never</b>"
                )
            elif s.get("status") == "active" and exp and exp > db.now():
                lines.append(
                    f"• <b>{title}</b>{course_str} — 🟢 Active\n"
                    f"  Plan: {utils.esc(s.get('plan_name', 'Member'))} | Left: <b>{fmt_remaining(exp)}</b>\n"
                    f"  Expires: <code>{exp_str}</code>"
                )
            else:
                lines.append(f"• <b>{title}</b>{course_str} — 🔴 {utils.esc(str(s.get('status', 'expired')).title())} (<code>{exp_str}</code>)")
    if pending:
        lines.append(f"\n⏳ You have <b>{pending}</b> payment request(s) waiting for admin verification.")
    lines.append("\n<i>Note: Membership grants regular group access only (not worker controls).</i>")
    markup = M([
        [B("💎 Buy / Renew Subscription", callback_data="pay:start")],
        [B("💬 Talk with Admin", callback_data="sup:start"), B("⬅️ Back", callback_data="pay:cancel")],
    ])
    return "\n".join(lines), markup


def _format_review_card(req: dict, status_banner: str | None = None) -> str:
    method_label = METHODS.get(req.get("method"), req.get("method", "Code"))
    uname = f"@{utils.esc(req['username'])}" if req.get("username") else "no username"
    header = status_banner or "💳 <b>New Membership Payment Request</b>"
    dur = _dur_label(req.get("days", 0))
    course_line = f"Course: <b>{utils.esc(req['course_name'])}</b>\n" if req.get("course_name") else ""
    return (
        f"{header}\n\n"
        f"Request ID: <code>{utils.esc(req['req_id'])}</code>\n"
        f"User: {utils.esc(req.get('full_name') or req['user_id'])} ({uname}) [<code>{req['user_id']}</code>]\n"
        f"{course_line}"
        f"Group: <b>{utils.esc(req.get('chat_title') or req['chat_id'])}</b> (<code>{req['chat_id']}</code>)\n"
        f"Plan: <b>{utils.esc(req['plan_name'])}</b> ({dur} — {utils.esc(req['price'])})\n"
        f"Method: <b>{utils.esc(method_label)}</b>\n"
        f"Redeem Code: <code>{utils.esc(req['code'])}</code>\n\n"
        "<i>Confirm you redeemed this code before tapping Verify.</i>"
    )


async def _notify_reviewers(bot: Client, req: dict) -> tuple[int | None, int | None]:
    """Post verification card to the configured review channel (or owner DMs if unset)."""
    st = await db.get_settings()
    ch_id = int(st.get("payment_channel_id") or 0)
    card_text = _format_review_card(req)
    markup = review_card_kb(req["req_id"])
    if ch_id:
        try:
            sent = await bot.send_message(ch_id, card_text, reply_markup=markup)
            return ch_id, sent.id
        except Exception as e:
            log.warning("Failed posting payment request to review channel %s: %s", ch_id, e)
    for oid in config.OWNER_IDS:
        try:
            await bot.send_message(oid, card_text, reply_markup=markup)
        except Exception:
            pass
    return None, None


async def _grant_membership_and_send_link(bot: Client, req: dict, admin_uid: int) -> tuple[bool, str, str | None]:
    """Create/extend monthly or one-time subscription, unban if needed, generate single-use invite link, and DM user."""
    chat_id = req["chat_id"]
    user_id = req["user_id"]
    days = int(req.get("days") or 0)
    now = db.now()

    existing = await db.subscriptions.find_one({"chat_id": chat_id, "user_id": user_id})
    already_lifetime = bool(existing and existing.get("status") == "active" and existing.get("is_lifetime"))
    is_lifetime = (days <= 0) or already_lifetime

    if is_lifetime:
        new_exp = None
        exp_str = "Never (One-Time Lifetime)"
    else:
        base_time = now
        if existing and existing.get("status") == "active":
            old_exp = db.ensure_utc(existing.get("expires_at"))
            if old_exp and old_exp > now:
                base_time = old_exp
        new_exp = base_time + timedelta(days=days)
        exp_str = new_exp.strftime("%Y-%m-%d %H:%M UTC")

    try:
        await bot.unban_chat_member(chat_id, user_id)
    except Exception:
        pass

    invite_url = None
    try:
        inv = await bot.create_chat_invite_link(
            chat_id,
            name=f"member-{user_id}",
            member_limit=1,
            expire_date=now + timedelta(hours=24),
        )
        invite_url = inv.invite_link
    except Exception as e:
        return False, f"Could not create single-use invite link (bot needs 'Invite Users via Link' admin right): {e}", None

    keep_started = existing and existing.get("status") == "active" and existing.get("started_at")

    expiry_note = (
        "You have permanent member access (One-Time Subscription — no expiry)."
        if is_lifetime
        else "You are added as a regular member and will be removed automatically when your subscription ends."
    )
    course_line = f"Course: <b>{utils.esc(req['course_name'])}</b>\n" if req.get("course_name") else ""
    dm_text = (
        "🎉 <b>Payment Verified — Membership Active!</b>\n\n"
        f"{course_line}"
        f"Group: <b>{utils.esc(req.get('chat_title') or chat_id)}</b>\n"
        f"Plan: <b>{utils.esc(req['plan_name'])}</b> ({_dur_label(days)})\n"
        f"Expires: <code>{exp_str}</code>\n\n"
        f"🔗 <b>Your Single-User Join Link</b> (valid once, expires in 24h):\n{invite_url}\n\n"
        f"<i>Do not share this link — it works for 1 user only. {expiry_note}</i>"
    )
    dm_msg_id = None
    dm_err = None
    try:
        sent_dm = await bot.send_message(
            user_id,
            dm_text,
            reply_markup=M([[B("📋 My Subscription", callback_data="pay:my")]]),
        )
        dm_msg_id = getattr(sent_dm, "id", None)
    except Exception as e:
        dm_err = e
        log.warning("Could not DM invite link to %s: %s", user_id, e)

    await db.subscriptions.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {
            "$set": {
                "chat_title": req.get("chat_title"),
                "course_name": req.get("course_name", ""),
                "full_name": req.get("full_name"),
                "username": req.get("username"),
                "plan_name": req.get("plan_name"),
                "is_lifetime": is_lifetime,
                "started_at": existing["started_at"] if keep_started else now,
                "expires_at": new_exp,
                "status": "active",
                "reminded_24h": is_lifetime,
                "removed_at": None,
                "fail_count": 0,
                "next_try": None,
                "approved_by": admin_uid,
                "invite_link": invite_url,
                "invite_revoked": False,
                "invite_revoked_at": None,
                "invite_dm_msg_id": dm_msg_id,
            },
            "$addToSet": {"invite_links": invite_url},
        },
        upsert=True,
    )
    await db.payment_requests.update_one(
        {"req_id": req["req_id"]},
        {
            "$set": {
                "invite_link": invite_url,
                "invite_revoked": False,
                "invite_dm_msg_id": dm_msg_id,
            }
        },
    )
    dur_log = "lifetime" if is_lifetime else f"+{days}d"
    await db.log("pay_approved", admin_uid, extra=f"{req['req_id']} user={user_id} {dur_log}", chat_id=chat_id)

    if dm_err:
        return True, f"Subscription activated ({exp_str}), but user blocked DM. Link: {invite_url}", exp_str

    return True, f"Activated ({exp_str}) & single-use link sent to user.", exp_str


async def _revoke_invite_links(bot: Client, chat_id: int, user_id: int) -> tuple[int, list[str]]:
    """Instantly revoke every tracked single-use invite link issued to (chat_id, user_id)."""
    links: list[str] = []
    sub = await db.subscriptions.find_one({"chat_id": chat_id, "user_id": user_id})
    if sub:
        if sub.get("invite_link"):
            links.append(sub["invite_link"])
        for u in sub.get("invite_links") or []:
            if u:
                links.append(u)
    async for req in db.payment_requests.find(
        {"chat_id": chat_id, "user_id": user_id, "invite_link": {"$exists": True}}
    ):
        u = req.get("invite_link")
        if u:
            links.append(u)

    # Deduplicate while preserving order
    unique_links: list[str] = []
    seen = set()
    for u in links:
        if u and u not in seen:
            seen.add(u)
            unique_links.append(u)

    revoked_count = 0
    failed: list[str] = []
    for link in unique_links:
        try:
            await bot.revoke_chat_invite_link(chat_id, link)
            revoked_count += 1
        except Exception as e:
            err_s = str(e).upper()
            if any(tok in err_s for tok in ("INVITE_HASH_EXPIRED", "INVITE_REVOKED", "INVITE_HASH_INVALID", "INVITE_REQUEST_SENT")):
                revoked_count += 1
            else:
                log.warning("Failed revoking invite link %s in %s: %s", link, chat_id, e)
                failed.append(f"{link}: {e}")
    return revoked_count, failed


async def _remove_member_from_group(
    bot: Client,
    chat_id: int,
    user_id: int,
    keep_banned: bool = False,
) -> tuple[bool, str | None]:
    """Remove a subscriber from the group/channel immediately.

    By default kicks via ban + unban so they can renew later; set keep_banned=True as a failsafe
    when an invite link could not be revoked so the user still cannot rejoin.
    """
    if await utils.is_admin(user_id):
        return True, "skipped_bot_admin"
    is_participant = True
    try:
        mem = await bot.get_chat_member(chat_id, user_id)
        if mem.status in (enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR):
            return True, "skipped_group_admin"
        if mem.status == enums.ChatMemberStatus.LEFT:
            is_participant = False
            if not keep_banned:
                return True, "not_joined"
        elif mem.status == enums.ChatMemberStatus.BANNED:
            return True, "already_removed"
    except Exception as e:
        err_s = str(e).upper()
        if "USER_NOT_PARTICIPANT" in err_s:
            is_participant = False
            if not keep_banned:
                return True, "not_joined"
    try:
        await bot.ban_chat_member(chat_id, user_id)
        if not keep_banned:
            await bot.unban_chat_member(chat_id, user_id)
        return True, "removed" if is_participant else "blocked"
    except Exception as e:
        return False, str(e)


async def _revoke_membership_and_links(
    bot: Client,
    chat_id: int,
    user_id: int,
    admin_uid: int,
) -> tuple[bool, str]:
    """Instantly revoke all join links for (chat_id, user_id) AND immediately remove the user if present."""
    now = db.now()
    sub = await db.subscriptions.find_one({"chat_id": chat_id, "user_id": user_id})
    title = (sub or {}).get("chat_title") or str(chat_id)
    dm_msg_ids: list[int] = []
    if sub and sub.get("invite_dm_msg_id"):
        dm_msg_ids.append(int(sub["invite_dm_msg_id"]))
    async for req in db.payment_requests.find(
        {"chat_id": chat_id, "user_id": user_id, "invite_dm_msg_id": {"$exists": True}}
    ):
        mid = req.get("invite_dm_msg_id")
        if mid and int(mid) not in dm_msg_ids:
            dm_msg_ids.append(int(mid))

    # 1. Instantly revoke every tracked channel/group invite link
    revoked_count, failed_links = await _revoke_invite_links(bot, chat_id, user_id)

    # 2. Immediately remove user from the group/channel (if link revoke failed, keep banned as failsafe)
    ok_remove, rem_note = await _remove_member_from_group(
        bot, chat_id, user_id, keep_banned=bool(failed_links)
    )

    # 3. Persist revoked state on subscription and payment requests
    await db.subscriptions.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {
            "$set": {
                "status": "revoked",
                "removed_at": now,
                "invite_revoked": True,
                "invite_revoked_at": now,
                "invite_links": [],
                "revoked_by": admin_uid,
            }
        },
        upsert=False,
    )
    await db.payment_requests.update_many(
        {"chat_id": chat_id, "user_id": user_id, "status": "approved"},
        {"$set": {"invite_revoked": True, "revoked_at": now, "revoked_by": admin_uid}},
    )
    await db.log(
        "sub_revoked",
        admin_uid,
        extra=f"user={user_id} links_revoked={revoked_count} links_failed={len(failed_links)} member={rem_note}",
        chat_id=chat_id,
    )

    # 4. Scrub the old invite link message in user's DM and notify them
    for mid in dm_msg_ids:
        try:
            await bot.edit_message_text(
                user_id,
                mid,
                f"🚫 <b>Join Link Revoked</b>\n\n"
                f"Your access and join link for <b>{utils.esc(title)}</b> have been revoked by an admin.",
            )
        except Exception:
            try:
                await bot.delete_messages(user_id, mid)
            except Exception:
                pass
    if rem_note not in ("skipped_bot_admin", "skipped_group_admin"):
        try:
            await bot.send_message(
                user_id,
                f"🚫 <b>Membership Revoked</b>\n\n"
                f"Your subscription for <b>{utils.esc(title)}</b> was revoked by an admin. "
                "Your join link has been disabled immediately and access to the group/channel has been removed.\n"
                "Tap <b>Talk with Admin</b> if you think this was a mistake.",
                reply_markup=M([[B("💬 Talk with Admin", callback_data="sup:start")]]),
            )
        except Exception:
            pass

    link_summary = (
        f"{revoked_count} invite link(s) revoked"
        if not failed_links
        else f"{revoked_count} link(s) revoked, {len(failed_links)} failed (user banned as failsafe)"
    )
    if not ok_remove:
        return False, f"{link_summary}; member removal failed: {rem_note}"
    if rem_note == "removed":
        return True, f"Removed from group/channel immediately & {link_summary}."
    if rem_note == "not_joined":
        return True, f"User had not joined yet & {link_summary}."
    if rem_note == "blocked":
        return True, f"User blocked from joining & {link_summary}."
    return True, f"Member status: {rem_note or 'removed'} & {link_summary}."


# ---------- background expiry analyzer ----------
async def check_expired_subscriptions(bot: Client):
    """Analyze active subscriptions: send 24h renewal warnings, revoke old links, and remove expired monthly members."""
    st = await db.get_settings()
    now = db.now()

    remind_hours = int(st.get("remind_before_hours", 24) or 0)
    if remind_hours > 0:
        cutoff = now + timedelta(hours=remind_hours)
        async for sub in db.subscriptions.find({
            "status": "active",
            "is_lifetime": {"$ne": True},
            "reminded_24h": {"$ne": True},
            "expires_at": {"$ne": None, "$gt": now, "$lte": cutoff},
        }):
            await db.subscriptions.update_one({"_id": sub["_id"]}, {"$set": {"reminded_24h": True}})
            title = utils.esc(sub.get("chat_title") or sub["chat_id"])
            try:
                await bot.send_message(
                    sub["user_id"],
                    f"⏰ <b>Subscription Expiring Soon</b>\n\n"
                    f"Your membership in <b>{title}</b> expires in <b>{fmt_remaining(sub['expires_at'])}</b>.\n"
                    "Renew now to avoid being removed automatically.",
                    reply_markup=M([[B("🔄 Renew Subscription", callback_data="pay:start")]]),
                )
            except Exception:
                pass

    if not st.get("auto_remove_expired", True):
        return

    query = {
        "status": "active",
        "is_lifetime": {"$ne": True},
        "expires_at": {"$ne": None, "$lte": now},
        "$or": [
            {"next_try": None},
            {"next_try": {"$exists": False}},
            {"next_try": {"$lte": now}},
        ],
    }
    ch_id = int(st.get("payment_channel_id") or 0)
    async for sub in db.subscriptions.find(query):
        cid, uid = sub["chat_id"], sub["user_id"]
        await _revoke_invite_links(bot, cid, uid)
        ok, note = await _remove_member_from_group(bot, cid, uid)
        if ok:
            await db.subscriptions.update_one(
                {"_id": sub["_id"]},
                {
                    "$set": {
                        "status": "expired",
                        "removed_at": now,
                        "invite_revoked": True,
                        "invite_revoked_at": now,
                        "invite_links": [],
                        "fail_count": 0,
                        "next_try": None,
                    }
                },
            )
            await db.log("sub_expired_removed", None, extra=f"user={uid} {note or 'kicked'}", chat_id=cid)
            title = utils.esc(sub.get("chat_title") or cid)
            if note not in ("skipped_bot_admin", "skipped_group_admin"):
                try:
                    await bot.send_message(
                        uid,
                        f"⌛ <b>Subscription Ended</b>\n\n"
                        f"Your membership in <b>{title}</b> has expired and you have been removed from the group.\n"
                        "Tap below anytime to purchase a new plan and rejoin.",
                        reply_markup=M([[B("💎 Renew Subscription", callback_data="pay:start")]]),
                    )
                except Exception:
                    pass
                if ch_id:
                    try:
                        await bot.send_message(
                            ch_id,
                            f"⏰ <b>Auto-Removed Expired Member</b>\n"
                            f"User: {utils.esc(sub.get('full_name') or uid)} [<code>{uid}</code>]\n"
                            f"Group: <b>{title}</b> (<code>{cid}</code>)",
                        )
                    except Exception:
                        pass
        else:
            fails = int(sub.get("fail_count", 0) or 0) + 1
            delay_secs = min(60 * (2 ** (fails - 1)), 1800)
            await db.subscriptions.update_one(
                {"_id": sub["_id"]},
                {"$set": {"fail_count": fails, "next_try": now + timedelta(seconds=delay_secs)}},
            )
            log.warning("Auto-remove failed for user %s in %s (%dx): %s", uid, cid, fails, note)


# ---------- conversation steps ----------
async def user_step(client: Client, m: Message, st: dict) -> bool:
    """Handle member payment code submission step. Returns True if handled."""
    uid = m.from_user.id
    if st.get("step") != "pay_code":
        return False

    raw_code = (m.text or "").strip()
    norm = _norm_code(raw_code)
    try:
        await m.delete()
    except Exception:
        pass

    sett = await db.get_settings()
    method_cur = st.get("method", "amazon")
    if len(norm) < 6 or len(raw_code) > 64:
        await m.reply(
            "❌ That doesn't look like a valid redeem code. Send the full Amazon Gift Card or Google Play Recharge Code, or tap Cancel.",
            reply_markup=pay_submit_code_kb(method_cur, _method_guide_url(sett, method_cur)),
        )
        return True

    dup = await db.payment_requests.find_one({"code_norm": norm, "status": {"$in": ["pending", "approved"]}})
    if dup:
        STATE.pop(uid, None)
        await m.reply(
            "⚠️ This code has already been submitted. If you believe this is a mistake, tap Talk with Admin.",
            reply_markup=kb.verify_kb(),
        )
        return True

    cid = int(st["chat_id"])
    plan_id = st["plan_id"]
    method = st["method"]
    course_id = st.get("course_id", "")
    course_name = st.get("course_name", "")
    g = await db.groups.find_one({"chat_id": cid, "active": True})
    p = await db.plans.find_one({"plan_id": plan_id, "active": True})
    STATE.pop(uid, None)
    if not g or not p:
        await m.reply("❌ Selected group or plan is no longer available.", reply_markup=kb.verify_kb())
        return True

    req_id = secrets.token_hex(4).upper()
    full_name = " ".join(x for x in (m.from_user.first_name, m.from_user.last_name) if x) or str(uid)
    req = {
        "req_id": req_id,
        "user_id": uid,
        "username": m.from_user.username or "",
        "full_name": full_name,
        "course_id": course_id,
        "course_name": course_name,
        "chat_id": cid,
        "chat_title": g.get("title") or str(cid),
        "plan_id": p["plan_id"],
        "plan_name": p["name"],
        "days": int(p["days"]),
        "price": p["price"],
        "method": method,
        "code": raw_code,
        "code_norm": norm,
        "status": "pending",
        "created_at": db.now(),
    }
    ch_id, ch_msg_id = await _notify_reviewers(client, req)
    req["channel_chat_id"] = ch_id
    req["channel_msg_id"] = ch_msg_id
    await db.payment_requests.insert_one(req)
    await db.log("pay_submitted", uid, extra=f"{req_id} {course_id} {method} {p['plan_id']}", chat_id=cid)

    course_line = f"Course: <b>{utils.esc(course_name)}</b>\n" if course_name else ""
    await m.reply(
        "✅ <b>Payment Request Submitted!</b>\n\n"
        f"Request ID: <code>{req_id}</code>\n"
        f"{course_line}"
        f"Group: <b>{utils.esc(req['chat_title'])}</b>\n"
        f"Plan: <b>{utils.esc(p['name'])}</b> ({_dur_label(p['days'])} — {utils.esc(p['price'])})\n"
        f"Method: <b>{utils.esc(METHODS.get(method, method))}</b>\n\n"
        "Your code has been forwarded to the admin verification channel. "
        "As soon as an admin confirms it, I will DM your <b>single-use join link</b> here.",
        reply_markup=M([
            [B("📋 My Subscription", callback_data="pay:my"), B("💬 Talk with Admin", callback_data="sup:start")],
        ]),
    )
    return True


async def admin_step(client: Client, m: Message, st: dict) -> bool:
    """Handle admin payment & MBBS course configuration steps."""
    uid = m.from_user.id
    step = st.get("step", "")

    if step == "p_channel":
        raw = m.text.strip()
        if not raw.lstrip("-").isdigit():
            await m.reply(
                "❌ Send a numeric channel ID (e.g. <code>-1001234567890</code>), or tap Cancel.",
                reply_markup=kb.cancel_kb("p:home"),
            )
            return True
        ch_id = int(raw)
        STATE.pop(uid, None)
        await db.set_setting("payment_channel_id", ch_id)
        await db.log("setting", uid, extra={"payment_channel_id": ch_id})
        t, k = await _pay_admin_text()
        await m.reply(f"✅ Payment review channel set to <code>{ch_id}</code>.\n\n" + t, reply_markup=k)
        return True

    if step.startswith("p_cdemo:"):
        cid = step.split(":", 1)[1]
        raw = m.text.strip()
        if raw.lower() in ("clear", "none", "off", "-"):
            val = ""
        elif _is_valid_url(raw):
            val = raw
        else:
            await m.reply(
                "❌ Send a valid URL starting with <code>https://</code> (or send <code>clear</code> to remove it).",
                reply_markup=kb.cancel_kb(f"p:course:{cid}"),
            )
            return True
        STATE.pop(uid, None)
        await db.courses.update_one({"course_id": cid}, {"$set": {"demo_url": val}})
        await db.log("course_demo", uid, extra=f"{cid}={val or 'cleared'}")
        t, k = await _course_detail_view(cid)
        await m.reply(f"✅ Demo link updated.\n\n" + (t or ""), reply_markup=k or kb.back_admin())
        return True

    if step.startswith("p_cname:"):
        cid = step.split(":", 1)[1]
        name = " ".join(m.text.strip().split())
        if not name or len(name) > 36:
            await m.reply(
                "❌ Enter a button label between 1 and 36 characters.",
                reply_markup=kb.cancel_kb(f"p:course:{cid}"),
            )
            return True
        STATE.pop(uid, None)
        await db.courses.update_one({"course_id": cid}, {"$set": {"name": name}})
        await db.log("course_rename", uid, extra=f"{cid}={name}")
        t, k = await _course_detail_view(cid)
        await m.reply(f"✅ Renamed to <b>{utils.esc(name)}</b>.\n\n" + (t or ""), reply_markup=k or kb.back_admin())
        return True

    if step.startswith("p_price:"):
        pid = step.split(":", 1)[1]
        new_price = _normalize_price(m.text)
        cancel_target = "p:pricing" if pid in CORE_PLANS else "p:plans"
        if not new_price:
            await m.reply(
                "❌ Enter a valid price (e.g. <code>₹299</code>, <code>499</code>, or <code>$9.99</code>), or tap Cancel.",
                reply_markup=kb.cancel_kb(cancel_target),
            )
            return True
        plan = await db.plans.find_one({"plan_id": pid})
        if not plan and pid in CORE_PLANS:
            plan = await _ensure_core_plan(pid)
        if not plan:
            STATE.pop(uid, None)
            t, k = await _pricing_panel_view()
            await m.reply("❌ Plan not found.\n\n" + t, reply_markup=k)
            return True
        STATE.pop(uid, None)
        await db.plans.update_one({"plan_id": pid}, {"$set": {"price": new_price}})
        await db.log("plan_price", uid, extra=f"{pid}={new_price}")
        t, k = await (_pricing_panel_view() if pid in CORE_PLANS else _plans_admin_view())
        await m.reply(
            f"✅ <b>{utils.esc(plan['name'])}</b> price updated to <b>{utils.esc(new_price)}</b>.\n\n" + t,
            reply_markup=k,
        )
        return True

    if step.startswith("p_days:"):
        pid = step.split(":", 1)[1]
        raw = m.text.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= 3650:
            await m.reply(
                "❌ Send the number of days between <code>1</code> and <code>3650</code> (e.g. <code>30</code>), or tap Cancel.",
                reply_markup=kb.cancel_kb("p:pricing"),
            )
            return True
        days = int(raw)
        STATE.pop(uid, None)
        await _ensure_core_plan(pid)
        await db.plans.update_one({"plan_id": pid}, {"$set": {"days": days}})
        await db.log("plan_days", uid, extra=f"{pid}={days}d")
        t, k = await _pricing_panel_view()
        await m.reply(f"✅ Monthly duration updated to <b>{days} days</b>.\n\n" + t, reply_markup=k)
        return True

    if step == "p_addplan":
        parts = [p.strip() for p in m.text.split("|")]
        if len(parts) < 3 or not parts[1].isdigit() or int(parts[1]) < 0 or int(parts[1]) > 3650:
            await m.reply(
                "❌ Format: <code>Plan Name | Days | Price</code>\n"
                "Use <code>0</code> days for a One-Time (Lifetime) plan.\n"
                "Example: <code>90 Days Quarterly | 90 | ₹799</code>",
                reply_markup=kb.cancel_kb("p:plans"),
            )
            return True
        name, days = parts[0], int(parts[1])
        price = _normalize_price(parts[2])
        if not name or not price:
            await m.reply("❌ Plan name and price cannot be empty.", reply_markup=kb.cancel_kb("p:plans"))
            return True
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:16] or secrets.token_hex(3)
        if await db.plans.find_one({"plan_id": slug}):
            slug = f"{slug}_{secrets.token_hex(2)}"
        STATE.pop(uid, None)
        await db.plans.insert_one({
            "plan_id": slug,
            "name": name,
            "kind": "onetime" if days == 0 else "monthly",
            "days": days,
            "price": price,
            "active": True,
        })
        await db.log("plan_add", uid, extra=f"{name} {days}d {price}")
        t, k = await _plans_admin_view()
        await m.reply(f"✅ Plan <b>{utils.esc(name)}</b> added ({_dur_label(days)} — {utils.esc(price)}).\n\n" + t, reply_markup=k)
        return True

    return False


async def _plans_admin_view() -> tuple[str, M]:
    plans = [p async for p in db.plans.find()]
    plans.sort(key=lambda p: (0 if p.get("plan_id") == "monthly" else 1 if p.get("plan_id") == "onetime" else 2, int(p.get("days") or 0)))
    rows = []
    for p in plans:
        pid = p["plan_id"]
        status_dot = "🟢" if p.get("active", True) else "🔴"
        dur = _short_dur(p.get("days", 0))
        edit_btn = B(f"✏️ {status_dot} {utils.clip(p['name'], 16)} ({dur} · {p['price']})", callback_data=f"p:price:{pid}")
        if pid in CORE_PLANS:
            rows.append([edit_btn, B("Toggle", callback_data=f"p:toggle:{pid}")])
        else:
            rows.append([edit_btn, B("🗑", callback_data=f"p:delplan:{pid}")])
    rows.append([B("💰 Monthly & One-Time Panel", callback_data="p:pricing")])
    rows.append([B("➕ Add Custom Plan", callback_data="p:addplan")])
    rows.append([B("⬅️ Payments", callback_data="p:home")])
    text = (
        "💎 <b>All Subscription Plans</b>\n\n"
        "Tap any plan to change its price, toggle visibility, or add extra plans (use 0 days for one-time lifetime)."
        if plans
        else "💎 <b>Subscription Plans</b>\n\nNo plans configured yet."
    )
    return text, M(rows)


async def _pending_admin_view() -> tuple[str, M]:
    reqs = [r async for r in db.payment_requests.find({"status": "pending"}).sort("created_at", 1).limit(20)]
    rows = [
        [B(
            f"⏳ {r['req_id']} · {utils.clip(r.get('course_name') or r.get('full_name') or r['user_id'], 18)} ({_short_dur(r.get('days', 0))})",
            callback_data=f"p:req:{r['req_id']}",
        )]
        for r in reqs
    ]
    rows.append([B("🔄 Refresh", callback_data="p:pending"), B("⬅️ Payments", callback_data="p:home")])
    text = (
        f"📥 <b>Pending Payment Requests ({len(reqs)})</b>\n\nTap a request to review and approve/reject:"
        if reqs
        else "📥 <b>Pending Payment Requests</b>\n\nNo pending requests right now."
    )
    return text, M(rows)


async def _subs_admin_view() -> tuple[str, M]:
    subs = [s async for s in db.subscriptions.find({"status": "active"}).sort("expires_at", 1).limit(25)]
    rows = [
        [B(
            f"👤 {utils.clip(s.get('full_name') or s['user_id'], 18)} · {fmt_remaining(s.get('expires_at'), bool(s.get('is_lifetime')))}",
            callback_data=f"p:sub:{s['chat_id']}:{s['user_id']}",
        )]
        for s in subs
    ]
    rows.append([B("🔄 Refresh", callback_data="p:subs"), B("⬅️ Payments", callback_data="p:home")])
    text = (
        f"👥 <b>Active Subscribers ({len(subs)})</b>\n\nTap a member to extend or revoke membership:"
        if subs
        else "👥 <b>Active Subscribers</b>\n\nNo active paid members yet."
    )
    return text, M(rows)


async def _render_methods_screen(course: dict, plan: dict, all_plans: list[dict]) -> tuple[str, M]:
    others = [x for x in all_plans if x["plan_id"] != plan["plan_id"]]
    text = (
        f"💳 <b>Choose Payment Method</b>\n\n"
        f"Course: <b>{utils.esc(course['name'])}</b>\n"
        f"Plan: <b>{utils.esc(plan['name'])}</b> ({_dur_label(plan['days'])} — <b>{utils.esc(plan['price'])}</b>)\n\n"
        "Select your payment method below:"
    )
    return text, pay_methods_kb(course["course_id"], plan["plan_id"], others)


def register(bot: Client):

    # ---------- user commands ----------
    @bot.on_message(filters.private & filters.command(["buy", "subscribe"]))
    async def buy_cmd(_, m: Message):
        courses = await _sorted_courses(enabled_only=True)
        if not courses:
            return await m.reply("❌ Subscriptions are temporarily unavailable. Please tap Talk with Admin.", reply_markup=kb.verify_kb())
        st = await db.get_settings()
        await m.reply(st.get("buy_text") or config.DEFAULT_BUY_TEXT, reply_markup=pay_courses_kb(courses))

    @bot.on_message(filters.private & filters.command("mysub"))
    async def mysub_cmd(_, m: Message):
        t, k = await _my_sub_text(m.from_user.id)
        await m.reply(t, reply_markup=k)

    # ---------- admin commands: /setprice & /setpaychannel ----------
    @bot.on_message(filters.private & filters.command("setprice"))
    async def set_price_cmd(_, m: Message):
        uid = m.from_user.id
        if not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        STATE.pop(uid, None)
        if len(m.command) >= 3:
            target = m.command[1].lower()
            if target in ("month", "monthly"):
                pid = "monthly"
            elif target in ("onetime", "one-time", "lifetime", "once"):
                pid = "onetime"
            else:
                return await m.reply(
                    "Usage: <code>/setprice</code> (opens panel)\n"
                    "Or: <code>/setprice monthly ₹399</code> / <code>/setprice onetime ₹1299</code>"
                )
            new_price = _normalize_price(" ".join(m.command[2:]))
            if not new_price:
                return await m.reply("❌ Invalid price. Example: <code>/setprice monthly ₹399</code>")
            plan = await _ensure_core_plan(pid)
            await db.plans.update_one({"plan_id": pid}, {"$set": {"price": new_price}})
            await db.log("plan_price", uid, extra=f"{pid}={new_price}")
            t, k = await _pricing_panel_view()
            return await m.reply(
                f"✅ <b>{utils.esc(plan['name'])}</b> price updated to <b>{utils.esc(new_price)}</b>.\n\n" + t,
                reply_markup=k,
            )
        t, k = await _pricing_panel_view()
        await m.reply(t, reply_markup=k)

    @bot.on_message(filters.private & filters.command("setdemo"))
    async def set_demo_cmd(_, m: Message):
        uid = m.from_user.id
        if not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        STATE.pop(uid, None)
        if len(m.command) < 3:
            t, k = await _courses_admin_view()
            return await m.reply(
                "Usage: <code>/setdemo &lt;1|2|3|4&gt; &lt;https://...|clear&gt;</code>\n"
                "Example: <code>/setdemo 1 https://t.me/mbbs_1st_demo</code>\n\n" + t,
                reply_markup=k,
            )
        target = m.command[1].lower().replace("mbbs", "")
        if target not in ("1", "2", "3", "4"):
            return await m.reply("❌ Choose year <code>1</code>, <code>2</code>, <code>3</code>, or <code>4</code>.")
        cid = f"mbbs{target}"
        raw = m.command[2].strip()
        if raw.lower() in ("clear", "none", "off", "-"):
            val = ""
        elif _is_valid_url(raw):
            val = raw
        else:
            return await m.reply("❌ Send a valid URL starting with <code>https://</code> (or <code>clear</code>).")
        await db.courses.update_one({"course_id": cid}, {"$set": {"demo_url": val}})
        await db.log("course_demo", uid, extra=f"{cid}={val or 'cleared'}")
        t, k = await _courses_admin_view()
        await m.reply(
            f"✅ <b>MBBS {target}{'st' if target == '1' else 'nd' if target == '2' else 'rd' if target == '3' else 'th'} Year</b> demo link updated.\n\n" + t,
            reply_markup=k,
        )

    @bot.on_message(filters.command("setpaychannel"))
    async def set_pay_channel(_, m: Message):
        uid = m.from_user.id if m.from_user else 0
        if uid and not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        if len(m.command) >= 2 and m.command[1].lstrip("-").isdigit():
            ch_id = int(m.command[1])
        else:
            ch_id = m.chat.id
        await db.set_setting("payment_channel_id", ch_id)
        await db.log("setting", uid or ch_id, extra={"payment_channel_id": ch_id})
        await m.reply(f"✅ Payment verification requests will now be sent to <code>{ch_id}</code>.")

    @bot.on_message(filters.private & filters.command("setguide"))
    async def set_guide_cmd(_, m: Message):
        uid = m.from_user.id
        if not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        STATE.pop(uid, None)
        if len(m.command) < 3:
            return await m.reply(
                "Usage: <code>/setguide &lt;amazon|gpay&gt; &lt;https://...|clear&gt;</code>\n"
                "Examples:\n"
                "• <code>/setguide amazon https://example.com/how-to-buy-amazon</code>\n"
                "• <code>/setguide gpay https://example.com/how-to-buy-gplay</code>"
            )
        target = m.command[1].lower()
        if target in ("amazon", "amzn"):
            key, label = "amazon_guide_url", "Amazon Gift Card"
        elif target in ("gpay", "google", "googleplay", "play"):
            key, label = "gpay_guide_url", "Google Play Recharge Code"
        else:
            return await m.reply("❌ Choose <code>amazon</code> or <code>gpay</code>.")
        raw = m.command[2].strip()
        if raw.lower() in ("clear", "none", "off", "-"):
            val = ""
        elif _is_valid_url(raw):
            val = raw
        else:
            return await m.reply("❌ Send a valid URL starting with <code>https://</code> (or <code>clear</code>).")
        await db.set_setting(key, val)
        await db.log("setting", uid, extra={key: val or "cleared"})
        await m.reply(f"✅ <b>{label}</b> 'How to Buy' link updated to: <code>{utils.esc(val) or '(cleared)'}</code>")

    @bot.on_message(filters.private & filters.command("revoke"))
    async def revoke_sub_cmd(_, m: Message):
        uid = m.from_user.id
        if not await utils.is_admin(uid):
            return await m.reply("⛔ Admins only.")
        STATE.pop(uid, None)
        if len(m.command) < 2 or not m.command[1].isdigit():
            return await m.reply(
                "Usage: <code>/revoke &lt;user_id&gt; [chat_id]</code>\n"
                "Instantly revokes the user's join link(s) and removes them from the group/channel immediately."
            )
        target_uid = int(m.command[1])
        chat_filter = {"user_id": target_uid}
        if len(m.command) >= 3 and m.command[2].lstrip("-").isdigit():
            chat_filter["chat_id"] = int(m.command[2])
        subs = [s async for s in db.subscriptions.find(chat_filter)]
        if not subs:
            return await m.reply(f"❌ No subscription found for user <code>{target_uid}</code>.")
        lines = []
        for s in subs:
            ok, summary = await _revoke_membership_and_links(bot, s["chat_id"], target_uid, uid)
            icon = "✅" if ok else "⚠️"
            lines.append(f"{icon} <b>{utils.esc(s.get('chat_title') or s['chat_id'])}</b>: {utils.esc(summary)}")
        await m.reply(f"🚫 <b>Revoke Result for</b> <code>{target_uid}</code>\n\n" + "\n".join(lines))

    # ---------- user payment callbacks (pay:*) ----------
    @bot.on_callback_query(filters.regex(r"^pay:"))
    async def pay_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        data = q.data[4:]

        if data == "cancel":
            STATE.pop(uid, None)
            await utils.safe_answer(q, "Back")
            from .handlers_private import get_start_text, worker_home_text
            if await utils.get_session(uid):
                t, k = await worker_home_text(uid)
                return await utils.safe_edit(q.message, t, reply_markup=k)
            mention = q.from_user.mention if hasattr(q.from_user, "mention") else utils.esc(q.from_user.first_name or "there")
            return await utils.safe_edit(q.message, await get_start_text(mention), reply_markup=kb.verify_kb())

        if data == "my":
            await utils.safe_answer(q)
            t, k = await _my_sub_text(uid)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "guide" or data.startswith("guide:"):
            meth = data.split(":", 1)[1] if ":" in data else "amazon"
            if meth == "amazon":
                tip = "Buy an Amazon Pay E-Gift Card from Amazon, Paytm, or PhonePe, then paste the 14-character claim code here."
            else:
                tip = "Buy a Google Play Recharge Code from Google Pay, Paytm, PhonePe, or Amazon, then paste the 16-character redeem code here."
            return await utils.safe_answer(q, tip, show_alert=True)

        if data == "start":
            STATE.pop(uid, None)
            courses = await _sorted_courses(enabled_only=True)
            if not courses:
                return await utils.safe_answer(q, "All MBBS subscription options are currently disabled by admin.", show_alert=True)
            st = await db.get_settings()
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                st.get("buy_text") or config.DEFAULT_BUY_TEXT,
                reply_markup=pay_courses_kb(courses),
            )

        if data.startswith("yr:"):
            cid = data[3:]
            c = await db.courses.find_one({"course_id": cid})
            if not c or not c.get("enabled", True):
                return await utils.safe_answer(q, "This MBBS year is currently disabled by admin.", show_alert=True)
            plans = await _sorted_active_plans()
            price_lines = "\n".join(
                f"• <b>{utils.esc(p['name'])}</b> ({_short_dur(p['days'])}): <b>{utils.esc(p['price'])}</b>"
                for p in plans
            ) or "<i>Contact admin for pricing</i>"
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"📘 <b>{utils.esc(c['name'])}</b>\n\n"
                f"{price_lines}\n\n"
                "Choose an option below (regular member access only):",
                reply_markup=pay_year_actions_kb(c),
            )

        if data.startswith("demo:"):
            cid = data[5:]
            c = await db.courses.find_one({"course_id": cid})
            if not c:
                return await utils.safe_answer(q, "Course not found.", show_alert=True)
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"🎬 <b>{utils.esc(c['name'])} — Demo</b>\n\n"
                "Admin has not linked a demo URL for this year yet. Tap <b>Talk with Admin</b> to request a demo preview, or tap <b>Buy</b> to continue.",
                reply_markup=M([
                    [B("💎 Buy", callback_data=f"pay:buy:{cid}"), B("💬 Talk with Admin", callback_data="sup:start")],
                    [B("⬅️ Back", callback_data=f"pay:yr:{cid}")],
                ]),
            )

        if data.startswith("buy:"):
            cid = data[4:]
            c = await db.courses.find_one({"course_id": cid, "enabled": True})
            plans = await _sorted_active_plans()
            if not c or not plans:
                return await utils.safe_answer(q, "Course or plans unavailable.", show_alert=True)
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"💎 <b>Buy — {utils.esc(c['name'])}</b>\n\nChoose your Monthly or One-Time subscription plan:",
                reply_markup=pay_plans_kb(cid, plans),
            )

        if data.startswith("methods:"):
            cid = data[8:]
            c = await db.courses.find_one({"course_id": cid, "enabled": True})
            plans = await _sorted_active_plans()
            if not c or not plans:
                return await utils.safe_answer(q, "Course or plans unavailable.", show_alert=True)
            default_plan = next((p for p in plans if p["plan_id"] == "monthly"), plans[0])
            await utils.safe_answer(q)
            t, k = await _render_methods_screen(c, default_plan, plans)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("plan:"):
            _, cid, plan_id = data.split(":", 2)
            c = await db.courses.find_one({"course_id": cid, "enabled": True})
            plans = await _sorted_active_plans()
            p = next((x for x in plans if x["plan_id"] == plan_id), None)
            if not c or not p:
                return await utils.safe_answer(q, "Plan unavailable.", show_alert=True)
            await utils.safe_answer(q)
            t, k = await _render_methods_screen(c, p, plans)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("meth:"):
            _, cid, plan_id, method = data.split(":", 3)
            if method not in METHODS:
                return await utils.safe_answer(q, "Unsupported method", show_alert=True)
            c = await db.courses.find_one({"course_id": cid, "enabled": True})
            p = await db.plans.find_one({"plan_id": plan_id, "active": True})
            if not c or not p:
                return await utils.safe_answer(q, "Course or plan unavailable.", show_alert=True)
            g = await _resolve_course_group(c)
            if not g:
                return await utils.safe_answer(q, "No group registered yet. Contact admin.", show_alert=True)
            STATE[uid] = {
                "step": "pay_code",
                "course_id": cid,
                "course_name": c["name"],
                "chat_id": g["chat_id"],
                "plan_id": plan_id,
                "method": method,
            }
            st = await db.get_settings()
            info_text = st.get("payment_info_text") or config.DEFAULT_PAYMENT_INFO_TEXT
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"🔑 <b>Submit {utils.esc(METHODS[method])}</b>\n\n"
                f"Course: <b>{utils.esc(c['name'])}</b>\n"
                f"Plan: <b>{utils.esc(p['name'])}</b> ({_dur_label(p['days'])} — <b>{utils.esc(p['price'])}</b>)\n\n"
                f"{info_text}",
                reply_markup=pay_submit_code_kb(method, _method_guide_url(st, method)),
            )

    # ---------- admin review channel approve/reject/revoke (payadm:*) ----------
    @bot.on_callback_query(filters.regex(r"^payadm:"))
    async def payadm_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await utils.is_admin(uid):
            return await utils.safe_answer(q, "⛔ Admins only.", show_alert=True)
        parts = q.data.split(":")
        action = parts[1]

        if action == "ok" and len(parts) >= 3:
            req_id = parts[2]
            req = await db.payment_requests.find_one_and_update(
                {"req_id": req_id, "status": "pending"},
                {"$set": {"status": "approved", "reviewed_by": uid, "reviewed_at": db.now()}},
            )
            if not req:
                return await utils.safe_answer(q, "Already processed or not found.", show_alert=True)
            await utils.safe_answer(q, "Verifying & creating single-use join link…")
            ok, msg, exp_str = await _grant_membership_and_send_link(bot, req, uid)
            if not ok:
                await db.payment_requests.update_one(
                    {"req_id": req_id},
                    {"$set": {"status": "pending", "reviewed_by": None, "reviewed_at": None}},
                )
                return await utils.safe_edit(
                    q.message,
                    _format_review_card(req) + f"\n\n❌ <b>Failed:</b> {utils.esc(msg)}",
                    reply_markup=review_card_kb(req_id),
                )
            admin_name = utils.esc(q.from_user.first_name or uid)
            banner = f"✅ <b>APPROVED</b> by {admin_name} (expires <code>{utils.esc(exp_str)}</code>)"
            return await utils.safe_edit(
                q.message,
                _format_review_card(req, banner) + f"\n\n{utils.esc(msg)}",
                reply_markup=approved_card_kb(req["chat_id"], req["user_id"]),
            )

        if action == "no" and len(parts) >= 3:
            req_id = parts[2]
            req = await db.payment_requests.find_one_and_update(
                {"req_id": req_id, "status": "pending"},
                {"$set": {"status": "rejected", "reviewed_by": uid, "reviewed_at": db.now()}},
            )
            if not req:
                return await utils.safe_answer(q, "Already processed or not found.", show_alert=True)
            await db.log("pay_rejected", uid, extra=f"{req_id} user={req['user_id']}", chat_id=req["chat_id"])
            await utils.safe_answer(q, "Request rejected")
            try:
                await bot.send_message(
                    req["user_id"],
                    f"❌ <b>Payment Rejected</b>\n\n"
                    f"Request <code>{utils.esc(req_id)}</code> could not be verified (invalid or already redeemed code).\n"
                    "Please check your code and try again, or tap Talk with Admin.",
                    reply_markup=M([[B("💎 Try Again", callback_data="pay:start"), B("💬 Talk with Admin", callback_data="sup:start")]]),
                )
            except Exception:
                pass
            admin_name = utils.esc(q.from_user.first_name or uid)
            return await utils.safe_edit(
                q.message,
                _format_review_card(req, f"❌ <b>REJECTED</b> by {admin_name}"),
                reply_markup=None,
            )

        if action == "revoke" and len(parts) >= 4:
            cid, target_uid = int(parts[2]), int(parts[3])
            ok, summary = await _revoke_membership_and_links(bot, cid, target_uid, uid)
            await utils.safe_answer(q, utils.clip(summary, 190), show_alert=True)
            return await utils.safe_edit(
                q.message,
                (q.message.text or "")
                + f"\n\n🚫 <b>REVOKED</b> by {utils.esc(q.from_user.first_name or uid)}\n"
                + f"<i>{utils.esc(summary)}</i>",
                reply_markup=None,
            )

    # ---------- admin panel payment, pricing & MBBS courses callbacks (p:*) ----------
    @bot.on_callback_query(filters.regex(r"^p:"))
    async def pay_admin_cb(_, q: CallbackQuery):
        uid = q.from_user.id
        if not await utils.is_admin(uid):
            return await utils.safe_answer(q, "Admins only", show_alert=True)
        data = q.data[2:]

        if data == "home":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _pay_admin_text()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "courses":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _courses_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("course:"):
            cid = data[7:]
            STATE.pop(uid, None)
            t, k = await _course_detail_view(cid)
            if not t:
                return await utils.safe_answer(q, "Course not found", show_alert=True)
            await utils.safe_answer(q)
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("ctoggle:"):
            cid = data[8:]
            c = await db.courses.find_one({"course_id": cid})
            if not c:
                return await utils.safe_answer(q, "Course not found", show_alert=True)
            new_on = not bool(c.get("enabled", True))
            await db.courses.update_one({"course_id": cid}, {"$set": {"enabled": new_on}})
            await db.log("course_toggle", uid, extra=f"{cid}={'ON' if new_on else 'OFF'}")
            await utils.safe_answer(q, f"{c['name']}: {'Enabled' if new_on else 'Disabled'}")
            t, k = await _courses_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("cdemo:"):
            cid = data[6:]
            c = await db.courses.find_one({"course_id": cid})
            if not c:
                return await utils.safe_answer(q, "Course not found", show_alert=True)
            STATE[uid] = {"step": f"p_cdemo:{cid}"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"🎬 <b>Set Separate Demo Link — {utils.esc(c['name'])}</b>\n\n"
                f"Current: <code>{utils.esc(c.get('demo_url') or '(not set)')}</code>\n\n"
                f"Send the dedicated Demo URL for <b>{utils.esc(c['name'])}</b> (starting with <code>https://</code>), or send <code>clear</code> to remove it.",
                reply_markup=kb.cancel_kb(f"p:course:{cid}"),
            )

        if data.startswith("cname:"):
            cid = data[6:]
            c = await db.courses.find_one({"course_id": cid})
            if not c:
                return await utils.safe_answer(q, "Course not found", show_alert=True)
            STATE[uid] = {"step": f"p_cname:{cid}"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"✏️ <b>Rename Button — {utils.esc(c['name'])}</b>\n\nSend the new button text:",
                reply_markup=kb.cancel_kb(f"p:course:{cid}"),
            )

        if data.startswith("cgrp:"):
            cid = data[5:]
            c = await db.courses.find_one({"course_id": cid})
            if not c:
                return await utils.safe_answer(q, "Course not found", show_alert=True)
            groups = [g async for g in db.groups.find({"active": True}).sort("title", 1)]
            rows = [
                [B(f"👥 {utils.clip(g.get('title') or g['chat_id'], 30)}", callback_data=f"p:cgrpset:{cid}:{g['chat_id']}")]
                for g in groups
            ]
            rows.append([B("🔄 Auto (Default Group)", callback_data=f"p:cgrpset:{cid}:0")])
            rows.append([B("⬅️ Back", callback_data=f"p:course:{cid}")])
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"👥 <b>Bind Target Group — {utils.esc(c['name'])}</b>\n\nSelect which group buyers of this year receive a single-use link for:",
                reply_markup=M(rows),
            )

        if data.startswith("cgrpset:"):
            _, cid, gid_s = data.split(":", 2)
            gid = int(gid_s)
            await db.courses.update_one({"course_id": cid}, {"$set": {"chat_id": gid}})
            await db.log("course_group", uid, extra=f"{cid}={gid}")
            await utils.safe_answer(q, "Target group updated")
            t, k = await _course_detail_view(cid)
            return await utils.safe_edit(q.message, t or "Updated", reply_markup=k or kb.back_admin())

        if data == "pricing":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _pricing_panel_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("price:"):
            pid = data[6:]
            plan = await db.plans.find_one({"plan_id": pid})
            if not plan and pid in CORE_PLANS:
                plan = await _ensure_core_plan(pid)
            if not plan:
                return await utils.safe_answer(q, "Plan not found", show_alert=True)
            STATE[uid] = {"step": f"p_price:{pid}"}
            cancel_cb = "p:pricing" if pid in CORE_PLANS else "p:plans"
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"💰 <b>Set Price — {utils.esc(plan['name'])}</b>\n\n"
                f"Current price: <b>{utils.esc(plan['price'])}</b> ({_dur_label(plan.get('days', 0))})\n\n"
                "Send the new price below (e.g. <code>₹399</code>, <code>499</code>, or <code>$9.99</code>).\n"
                "<i>Numbers without a symbol automatically format as ₹.</i>",
                reply_markup=kb.cancel_kb(cancel_cb),
            )

        if data.startswith("days:"):
            pid = data[5:]
            plan = await _ensure_core_plan(pid)
            STATE[uid] = {"step": f"p_days:{pid}"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                f"⏱ <b>Set Duration — {utils.esc(plan['name'])}</b>\n\n"
                f"Current duration: <b>{int(plan.get('days') or 30)} days</b>\n\n"
                "Send the new duration in days (e.g. <code>30</code>, <code>28</code>, or <code>31</code>):",
                reply_markup=kb.cancel_kb("p:pricing"),
            )

        if data.startswith("toggle:"):
            pid = data[7:]
            plan = await db.plans.find_one({"plan_id": pid})
            if not plan and pid in CORE_PLANS:
                plan = await _ensure_core_plan(pid)
            if not plan:
                return await utils.safe_answer(q, "Plan not found", show_alert=True)
            new_active = not bool(plan.get("active", True))
            await db.plans.update_one({"plan_id": pid}, {"$set": {"active": new_active}})
            await db.log("plan_toggle", uid, extra=f"{pid}={'ON' if new_active else 'OFF'}")
            await utils.safe_answer(q, f"{plan['name']}: {'Visible' if new_active else 'Hidden'}")
            t, k = await _pricing_panel_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "autoremove":
            st = await db.get_settings()
            new_val = not bool(st.get("auto_remove_expired", True))
            await db.set_setting("auto_remove_expired", new_val)
            await db.log("setting", uid, extra={"auto_remove_expired": new_val})
            await utils.safe_answer(q, f"Auto-remove {'ON' if new_val else 'OFF'}")
            t, k = await _pay_admin_text()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "channel":
            STATE[uid] = {"step": "p_channel"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                "📢 <b>Set Payment Review Channel</b>\n\n"
                "1. Add this bot as admin in your private review channel.\n"
                "2. Send the channel ID here (e.g. <code>-1001234567890</code>), OR send <code>/setpaychannel</code> directly inside that channel.",
                reply_markup=kb.cancel_kb("p:home"),
            )

        if data == "plans":
            STATE.pop(uid, None)
            await utils.safe_answer(q)
            t, k = await _plans_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "addplan":
            STATE[uid] = {"step": "p_addplan"}
            await utils.safe_answer(q)
            return await utils.safe_edit(
                q.message,
                "➕ <b>Add Custom Subscription Plan</b>\n\n"
                "Send: <code>Plan Name | Days | Price</code>\n"
                "Use <code>0</code> days for a One-Time (Lifetime) plan.\n"
                "Example: <code>90 Days Quarterly | 90 | ₹799</code>",
                reply_markup=kb.cancel_kb("p:plans"),
            )

        if data.startswith("delplan:"):
            pid = data[8:]
            if pid in CORE_PLANS:
                return await utils.safe_answer(q, "Core Monthly/One-Time plans can be hidden via Toggle instead.", show_alert=True)
            await db.plans.delete_one({"plan_id": pid})
            await db.log("plan_del", uid, extra=pid)
            await utils.safe_answer(q, "Plan deleted")
            t, k = await _plans_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data == "pending":
            await utils.safe_answer(q)
            t, k = await _pending_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("req:"):
            req_id = data[4:]
            req = await db.payment_requests.find_one({"req_id": req_id})
            if not req or req.get("status") != "pending":
                await utils.safe_answer(q, "Request already processed", show_alert=True)
                t, k = await _pending_admin_view()
                return await utils.safe_edit(q.message, t, reply_markup=k)
            await utils.safe_answer(q)
            markup = M([
                [B("✅ Verify & Send Join Link", callback_data=f"payadm:ok:{req_id}")],
                [B("❌ Reject (Invalid Code)", callback_data=f"payadm:no:{req_id}")],
                [B("⬅️ Pending list", callback_data="p:pending")],
            ])
            return await utils.safe_edit(q.message, _format_review_card(req), reply_markup=markup)

        if data == "subs":
            await utils.safe_answer(q)
            t, k = await _subs_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)

        if data.startswith("sub:"):
            _, cid_s, target_s = data.split(":", 2)
            cid, target_uid = int(cid_s), int(target_s)
            sub = await db.subscriptions.find_one({"chat_id": cid, "user_id": target_uid})
            if not sub:
                await utils.safe_answer(q, "Subscription not found", show_alert=True)
                t, k = await _subs_admin_view()
                return await utils.safe_edit(q.message, t, reply_markup=k)
            await utils.safe_answer(q)
            is_life = bool(sub.get("is_lifetime") or sub.get("expires_at") is None)
            exp = db.ensure_utc(sub.get("expires_at"))
            exp_str = "Never (One-Time Lifetime)" if is_life else (exp.strftime("%Y-%m-%d %H:%M UTC") if exp else "-")
            course_line = f"Course: <b>{utils.esc(sub['course_name'])}</b>\n" if sub.get("course_name") else ""
            text = (
                f"👤 <b>{utils.esc(sub.get('full_name') or target_uid)}</b> (<code>{target_uid}</code>)\n"
                f"{course_line}"
                f"Group: <b>{utils.esc(sub.get('chat_title') or cid)}</b>\n"
                f"Plan: {utils.esc(sub.get('plan_name', 'Member'))}\n"
                f"Status: <b>{utils.esc(sub.get('status'))}</b>\n"
                f"Remaining: <b>{fmt_remaining(exp, is_life)}</b> (<code>{exp_str}</code>)"
            )
            btn_rows = []
            if not is_life:
                btn_rows.append([B("➕ Extend +30 days", callback_data=f"p:ext:{cid}:{target_uid}")])
            btn_rows.append([B("🚫 Revoke & Remove Now", callback_data=f"payadm:revoke:{cid}:{target_uid}")])
            btn_rows.append([B("⬅️ Subscribers", callback_data="p:subs")])
            return await utils.safe_edit(q.message, text, reply_markup=M(btn_rows))

        if data.startswith("ext:"):
            _, cid_s, target_s = data.split(":", 2)
            cid, target_uid = int(cid_s), int(target_s)
            sub = await db.subscriptions.find_one({"chat_id": cid, "user_id": target_uid})
            if not sub:
                return await utils.safe_answer(q, "Subscription not found", show_alert=True)
            if sub.get("is_lifetime"):
                return await utils.safe_answer(q, "Already a One-Time Lifetime member.", show_alert=True)
            base = db.ensure_utc(sub.get("expires_at"))
            if not base or base < db.now():
                base = db.now()
            new_exp = base + timedelta(days=30)
            await db.subscriptions.update_one(
                {"_id": sub["_id"]},
                {"$set": {"expires_at": new_exp, "status": "active", "reminded_24h": False}},
            )
            await db.log("sub_extend", uid, extra=f"user={target_uid} +30d", chat_id=cid)
            await utils.safe_answer(q, "Extended by +30 days", show_alert=True)
            t, k = await _subs_admin_view()
            return await utils.safe_edit(q.message, t, reply_markup=k)
