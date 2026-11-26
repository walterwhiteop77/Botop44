import os
from dotenv import load_dotenv

load_dotenv()

API_ID = int(os.environ.get("API_ID", "0"))
API_HASH = os.environ.get("API_HASH", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "guardbot")
OWNER_IDS = {int(x) for x in os.environ.get("OWNER_IDS", "").replace(" ", "").split(",") if x}
SESSION_STRING = os.environ.get("SESSION_STRING", "").strip()
PORT = int(os.environ.get("PORT", "8080"))

# Defaults (admins can change these from the bot; stored in MongoDB)
DEFAULT_SETTINGS = {
    "auto_off_minutes": 5,      # protection auto turns off after N minutes
    "daily_limit": 3,           # toggles per worker per day
    "session_minutes": 30,      # how long a verified login lasts
    "max_login_attempts": 5,    # failed attempts before temporary lock
    "lock_minutes": 15,
    "welcome_enabled": True,
    "welcome_text": "Welcome {mention} to {chat}! Please read the rules.",
    "warn_limit": 3,
}
