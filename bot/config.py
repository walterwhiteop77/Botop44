import os
from dotenv import load_dotenv

load_dotenv()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _parse_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in raw.replace(" ", "").split(","):
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


API_ID = _env_int("API_ID", 0)
API_HASH = os.environ.get("API_HASH", "").strip()
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017").strip()
DB_NAME = os.environ.get("DB_NAME", "guardbot").strip() or "guardbot"
OWNER_IDS = _parse_ids(os.environ.get("OWNER_IDS", ""))
SESSION_STRING = os.environ.get("SESSION_STRING", "").strip()
SESSION_SECRET = os.environ.get("SESSION_SECRET", "").strip()
PAYMENT_CHANNEL_ID = _env_int("PAYMENT_CHANNEL_ID", 0)
PORT = _env_int("PORT", 8080)

# Defaults (admins can change these from the bot; stored in MongoDB)
DEFAULT_SETTINGS = {
    "auto_on_minutes": 5,       # protection auto turns back ON after N minutes (0 = disabled)
    "daily_limit": 3,           # OFF unlocks allowed per worker per day
    "session_minutes": 30,      # how long a verified login lasts
    "max_login_attempts": 5,    # failed attempts before temporary lock
    "lock_minutes": 15,
    "welcome_enabled": True,
    "welcome_text": "Welcome {mention} to {chat}! Please read the rules.",
    "warn_limit": 3,
    "payment_channel_id": PAYMENT_CHANNEL_ID,
    "auto_remove_expired": True,
    "remind_before_hours": 24,
}

# Seeded into MongoDB on first boot (editable anytime via /admin -> Set Prices or /setprice)
DEFAULT_PLANS = [
    {"plan_id": "monthly", "name": "Monthly Subscription", "kind": "monthly", "days": 30, "price": "₹299", "active": True},
    {"plan_id": "onetime", "name": "One-Time Subscription", "kind": "onetime", "days": 0, "price": "₹999", "active": True},
]
