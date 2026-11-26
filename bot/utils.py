from datetime import timedelta
from .config import OWNER_IDS
from . import db


async def is_admin(user_id: int) -> bool:
    if user_id in OWNER_IDS:
        return True
    return await db.admins.find_one({"user_id": user_id}) is not None


async def get_session(user_id: int):
    s = await db.sessions.find_one({"user_id": user_id})
    if not s:
        return None
    exp = s["expires_at"]
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=db.now().tzinfo)
    if exp < db.now():
        await db.sessions.delete_one({"user_id": user_id})
        return None
    w = await db.workers.find_one({"login_id": s["login_id"], "active": True})
    return s if w else None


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
    await db.usage.update_one({"login_id": login_id, "day": db.today()},
                              {"$inc": {"count": 1}}, upsert=True)


def fmt_left(dt):
    if not dt:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=db.now().tzinfo)
    secs = int((dt - db.now()).total_seconds())
    if secs <= 0:
        return "0s"
    return f"{secs // 60}m {secs % 60}s"
