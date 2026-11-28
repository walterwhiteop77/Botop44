import asyncio
import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timezone
import bcrypt
from motor.motor_asyncio import AsyncIOMotorClient
from .config import (
    MONGO_URI,
    DB_NAME,
    DEFAULT_SETTINGS,
    DEFAULT_PLANS,
    DEFAULT_COURSES,
    SESSION_SECRET,
    API_HASH,
    BOT_TOKEN,
)

client = AsyncIOMotorClient(MONGO_URI)
db = client[DB_NAME]

workers = db.workers                    # {login_id, secret_hash, name, tg_id(optional bind), active, created_at}
admins = db.admins                      # {user_id}
groups = db.groups                      # {chat_id, title, active, protected, on_at, enabled_by, disabled_by, rules}
sessions = db.sessions                  # {user_id, login_id, expires_at}
usage = db.usage                        # {login_id, day, count}
logs = db.logs                          # {action, by, login_id, chat_id, extra, at}
settings_col = db.settings              # {_id: "global", ...}
warns = db.warns                        # {chat_id, user_id, count}
attempts = db.attempts                  # {user_id, count, locked_until}
plans = db.plans                        # {plan_id, name, days, price, active}
courses = db.courses                    # {course_id, name, order, enabled, demo_url, chat_id}
payment_requests = db.payment_requests  # {req_id, user_id, chat_id, course_id, plan_id, method, code, code_norm, status, ...}
subscriptions = db.subscriptions        # {chat_id, user_id, course_name, plan_name, started_at, expires_at, status, ...}
support_map = db.support_map            # {admin_chat_id, admin_msg_id, user_id, user_name, created_at}
support_blocked = db.support_blocked    # {user_id, blocked_by, at}

CI = {"locale": "en", "strength": 2}    # case-insensitive Login ID match


def now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def today() -> str:
    return now().strftime("%Y-%m-%d")


async def init_indexes():
    await workers.create_index("login_id", unique=True)
    await admins.create_index("user_id", unique=True)
    await groups.create_index("chat_id", unique=True)
    await groups.create_index("active")
    await sessions.create_index("user_id", unique=True)
    await sessions.create_index("expires_at", expireAfterSeconds=0)
    await usage.create_index([("login_id", 1), ("day", 1)], unique=True)
    await warns.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    await attempts.create_index("user_id", unique=True)
    await logs.create_index([("at", -1)])
    await plans.create_index("plan_id", unique=True)
    await courses.create_index("course_id", unique=True)
    await payment_requests.create_index("req_id", unique=True)
    await payment_requests.create_index("status")
    await payment_requests.create_index("code_norm")
    await subscriptions.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    await subscriptions.create_index([("status", 1), ("expires_at", 1)])
    await support_map.create_index([("admin_chat_id", 1), ("admin_msg_id", 1)], unique=True)
    await support_blocked.create_index("user_id", unique=True)


async def ensure_default_plans():
    for p in DEFAULT_PLANS:
        await plans.update_one({"plan_id": p["plan_id"]}, {"$setOnInsert": dict(p)}, upsert=True)


async def ensure_default_courses():
    for c in DEFAULT_COURSES:
        await courses.update_one({"course_id": c["course_id"]}, {"$setOnInsert": dict(c)}, upsert=True)


# ---------- settings ----------
async def get_settings() -> dict:
    doc = await settings_col.find_one({"_id": "global"}) or {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: v for k, v in doc.items() if k != "_id"})
    return merged


async def set_setting(key: str, value):
    await settings_col.update_one({"_id": "global"}, {"$set": {key: value}}, upsert=True)


# ---------- passwords (bcrypt) ----------
def hash_secret(secret: str) -> str:
    return bcrypt.hashpw(secret.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def check_secret(secret: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(secret.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


async def hash_secret_async(secret: str) -> str:
    return await asyncio.to_thread(hash_secret, secret)


async def check_secret_async(secret: str, hashed: str) -> bool:
    return await asyncio.to_thread(check_secret, secret, hashed)


# ---------- helper session encryption at rest (stdlib, zero extra deps) ----------
def _session_key() -> bytes:
    seed = (SESSION_SECRET or f"{API_HASH}:{BOT_TOKEN}").encode("utf-8")
    return hashlib.sha256(seed + b":guardbot-session-v1").digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(out[:length])


def encrypt_session(plain: str) -> str:
    if not plain:
        return ""
    key = _session_key()
    nonce = secrets.token_bytes(16)
    data = plain.encode("utf-8")
    ks = _keystream(key, nonce, len(data))
    ct = bytes(a ^ b for a, b in zip(data, ks))
    mac = hmac.new(key, b"enc1:" + nonce + ct, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")
    return f"enc1:{token}"


def decrypt_session(stored: str) -> str:
    if not stored:
        return ""
    if not stored.startswith("enc1:"):
        return stored
    raw = base64.urlsafe_b64decode(stored[5:].encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Corrupted encrypted session")
    nonce, mac, ct = raw[:16], raw[16:48], raw[48:]
    key = _session_key()
    expected = hmac.new(key, b"enc1:" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("Session MAC verification failed (check SESSION_SECRET / BOT_TOKEN)")
    ks = _keystream(key, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")


async def log(action: str, by=None, login_id=None, chat_id=None, extra=None):
    await logs.insert_one({
        "action": action,
        "by": by,
        "login_id": login_id,
        "chat_id": chat_id,
        "extra": extra,
        "at": now(),
    })
