import html
import logging
from datetime import timedelta
from pyrogram.errors import MessageNotModified, QueryIdInvalid
from pymongo import ReturnDocument
from .config import OWNER_IDS
from . import db

log = logging.getLogger("utils")


def esc(val) -> str:
    """Escape dynamic text safely for Telegram HTML parse mode."""
    return html.escape(str(val if val is not None else ""), quote=False)


def clip(text: str, limit: int = 32) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def safe_answer(q, text: str = "", show_alert: bool = False):
    """Always answer inline callback queries so Telegram never leaves buttons spinning."""
    try:
        await q.answer(text, show_alert=show_alert)
    except QueryIdInvalid:
        pass
    except Exception as e:
        log.debug("callback answer skipped: %s", e)


async def safe_edit(msg, text: str, reply_markup=None):
    """Edit an inline message safely without crashing on MessageNotModified."""
    try:
        return await msg.edit_text(text, reply_markup=reply_markup)
    except MessageNotModified:
        return msg
    except Exception as e:
        log.warning("edit_text failed (%s); sending fallback message", e)
        try:
            return await msg.reply(text, reply_markup=reply_markup)
        except Exception:
            return None


def is_owner(user_id: int) -> bool:
    return user_id in OWNER_IDS


async def is_admin(user_id: int) -> bool:
    if user_id in OWNER_IDS:
        return True
    return await db.admins.find_one({"user_id": user_id}) is not None


async def get_session(user_id: int):
    s = await db.sessions.find_one({"user_id": user_id})
    if not s:
        return None
    exp = db.ensure_utc(s.get("expires_at"))
    if not exp or exp < db.now():
        await db.sessions.delete_one({"user_id": user_id})
        return None
    w = await db.workers.find_one({"login_id": s["login_id"], "active": True}, collation=db.CI)
    if not w:
        await db.sessions.delete_one({"user_id": user_id})
        return None
    if w.get("tg_id") and w["tg_id"] != user_id:
        await db.sessions.delete_one({"user_id": user_id})
        return None
    return s


async def create_session(user_id: int, login_id: str):
    st = await db.get_settings()
    await db.sessions.update_one(
        {"user_id": user_id},
        {"$set": {"login_id": login_id, "expires_at": db.now() + timedelta(minutes=st["session_minutes"])}},
        upsert=True,
    )


async def used_today(login_id: str) -> int:
    d = await db.usage.find_one({"login_id": login_id, "day": db.today()})
    return d["count"] if d else 0


async def add_usage(login_id: str):
    await db.usage.update_one(
        {"login_id": login_id, "day": db.today()},
        {"$inc": {"count": 1}},
        upsert=True,
    )


async def reserve_usage(login_id: str, limit: int) -> tuple[bool, int]:
    """Atomically increment daily usage if below limit. Returns (allowed, new_count)."""
    day = db.today()
    doc = await db.usage.find_one_and_update(
        {"login_id": login_id, "day": day},
        {"$inc": {"count": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    count = doc["count"]
    if count > limit:
        await db.usage.update_one({"login_id": login_id, "day": day}, {"$inc": {"count": -1}})
        return False, count - 1
    return True, count


async def refund_usage(login_id: str):
    """Roll back a reserved toggle when Telegram rejects the operation."""
    await db.usage.update_one(
        {"login_id": login_id, "day": db.today(), "count": {"$gt": 0}},
        {"$inc": {"count": -1}},
    )


def fmt_left(dt) -> str:
    dt = db.ensure_utc(dt)
    if not dt:
        return "-"
    secs = int((dt - db.now()).total_seconds())
    if secs <= 0:
        return "0s"
    return f"{secs // 60}m {secs % 60}s"
