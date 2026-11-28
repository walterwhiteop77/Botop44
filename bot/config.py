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
SUPPORT_CHAT_ID = _env_int("SUPPORT_CHAT_ID", 0)
PORT = _env_int("PORT", 8080)

DEFAULT_START_TEXT = (
    "👋 <b>Welcome {mention}!</b>\n\n"
    "• <b>Students / Members:</b> Tap <b>Buy Subscription</b> to select your MBBS Year, view a Demo, and subscribe using an Amazon Gift Card or Google Play Recharge Code.\n"
    "• <b>Need Help?</b> Tap <b>Talk with Admin</b> for live chat support.\n"
    "• <b>Authorised Workers:</b> Tap <b>Worker Verify</b> to log in with staff credentials."
)

DEFAULT_HELP_TEXT = (
    "<b>🤖 GuardBot Help</b>\n\n"
    "<b>Subscriptions (MBBS 1st–4th Year)</b>\n"
    "/buy or /subscribe – choose your MBBS year, preview Demo, and pay via Amazon Gift Card or Google Play Recharge Code\n"
    "/mysub – check your active membership status & expiry\n"
    "/support – talk directly with an admin (live support chat)\n\n"
    "<i>Paid members receive a single-use join link as regular group members only (no worker controls).</i>\n\n"
    "<b>Workers</b>\n"
    "/start – open panel • /logout – end session • /cancel – cancel input\n\n"
    "<b>Admins</b>\n"
    "/admin – full panel • /setprice – set Monthly & One-Time prices • /setpaychannel • /setsupportchat • /userbot"
)

DEFAULT_BUY_TEXT = (
    "📚 <b>Buy MBBS Subscription</b>\n\n"
    "Select your MBBS year below to view Demo, check Monthly / One-Time prices, and choose your payment method:"
)

DEFAULT_PAYMENT_INFO_TEXT = (
    "Paste your full redeem code below. Your message will be deleted immediately and sent securely "
    "to the admin verification channel. Once verified, you will receive your single-use join link here."
)

DEFAULT_SUPPORT_WELCOME_TEXT = (
    "💬 <b>Live Support — Talk with Admin</b>\n\n"
    "Send your message, photo, or question below. It will be delivered directly to our admin team, "
    "and their reply will appear right here in this chat.\n\n"
    "<i>Tap End Support Chat when you are done.</i>"
)

# Defaults (admins can change all of these from /admin; stored in MongoDB)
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
    "support_chat_id": SUPPORT_CHAT_ID,
    "auto_remove_expired": True,
    "remind_before_hours": 24,
    "start_text": DEFAULT_START_TEXT,
    "help_text": DEFAULT_HELP_TEXT,
    "buy_text": DEFAULT_BUY_TEXT,
    "payment_info_text": DEFAULT_PAYMENT_INFO_TEXT,
    "amazon_guide_url": "",
    "gpay_guide_url": "",
    "support_welcome_text": DEFAULT_SUPPORT_WELCOME_TEXT,
}

# Seeded into MongoDB on first boot (editable anytime via /admin -> Set Prices or /setprice)
DEFAULT_PLANS = [
    {"plan_id": "monthly", "name": "Monthly Subscription", "kind": "monthly", "days": 30, "price": "₹299", "active": True},
    {"plan_id": "onetime", "name": "One-Time Subscription", "kind": "onetime", "days": 0, "price": "₹999", "active": True},
]

# Seeded into MongoDB on first boot (admins can enable/disable each button, set Demo URL, or bind a group in /admin)
DEFAULT_COURSES = [
    {"course_id": "mbbs1", "name": "MBBS 1st Year", "order": 1, "enabled": True, "demo_url": "", "chat_id": 0},
    {"course_id": "mbbs2", "name": "MBBS 2nd Year", "order": 2, "enabled": True, "demo_url": "", "chat_id": 0},
    {"course_id": "mbbs3", "name": "MBBS 3rd Year", "order": 3, "enabled": True, "demo_url": "", "chat_id": 0},
    {"course_id": "mbbs4", "name": "MBBS 4th Year", "order": 4, "enabled": True, "demo_url": "", "chat_id": 0},
]
