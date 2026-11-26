from datetime import datetime, timezone
import bcrypt
from motor.motor_asyncio import AsyncIOMotorClient
from .config import MONGO_URI, DB_NAME, DEFAULT_SETTINGS

client = AsyncIOMotorClient(MONGO_URI)
db = client[DB_NAME]

workers = db.workers        # {login_id, secret_hash, name, tg_id(optional bind), active, created_at}
admins = db.admins          # {user_id}
groups = db.groups          # {chat_id, title, protected, off_at, enabled_by}
sessions = db.sessions      # {user_id, login_id, expires_at}
usage = db.usage            # {login_id, day, count}
logs = db.logs              # {action, by, login_id, chat_id, at}
settings_col = db.settings  # {_id: "global", ...}
warns = db.warns            # {chat_id, user_id, count}
attempts = db.attempts      # {user_id, count, locked_until}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().strftime("%Y-%m-%d")


async def init_indexes():
    await workers.create_index("login_id", unique=True)
    await admins.create_index("user_id", unique=True)
    await groups.create_index("chat_id", unique=True)
    await sessions.create_index("user_id", unique=True)
    await sessions.create_index("expires_at", expireAfterSeconds=0)
    await usage.create_index([("login_id", 1), ("day", 1)], unique=True)
    await warns.create_index([("chat_id", 1), ("user_id", 1)], unique=True)


# ---------- settings ----------
async def get_settings():
    doc = await settings_col.find_one({"_id": "global"}) or {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: v for k, v in doc.items() if k != "_id"})
    return merged


async def set_setting(key, value):
    await settings_col.update_one({"_id": "global"}, {"$set": {key: value}}, upsert=True)


# ---------- passwords ----------
def hash_secret(secret: str) -> str:
    return bcrypt.hashpw(secret.encode(), bcrypt.gensalt()).decode()


def check_secret(secret: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(secret.encode(), hashed.encode())
    except Exception:
        return False


async def log(action, by=None, login_id=None, chat_id=None, extra=None):
    await logs.insert_one({"action": action, "by": by, "login_id": login_id,
                           "chat_id": chat_id, "extra": extra, "at": now()})
