"""Turning Telegram's 'Restrict saving content' (protected content) on/off for a group."""
import logging
from datetime import timedelta
from pyrogram import Client
from . import db

log = logging.getLogger("protect")
_clients = {"bot": None, "user": None}


def register(bot: Client, user: Client | None = None):
    _clients["bot"] = bot
    _clients["user"] = user


def set_user(user):
    _clients["user"] = user


async def _toggle(chat_id: int, enabled: bool):
    errors = []
    for key in ("user", "bot"):  # helper account first (bots are usually refused)
        c = _clients[key]
        if not c:
            continue
        try:
            await c.set_chat_protected_content(chat_id, enabled)
            return True, None
        except Exception as e:  # try next client
            errors.append(f"{key}: {e}")
            log.warning("toggle via %s failed: %s", key, e)
    return False, (" | ".join(errors) or "no client") + "\nTip: log in a helper account in /userbot"


async def turn_on(chat_id: int, by: int, login_id: str | None):
    ok, err = await _toggle(chat_id, True)
    if not ok:
        return False, err
    await db.groups.update_one({"chat_id": chat_id},
                               {"$set": {"protected": True, "on_at": None, "off_at": None, "enabled_by": login_id}})
    await db.log("protect_on", by, login_id, chat_id)
    return True, None


async def turn_off(chat_id: int, by, login_id, reason="manual"):
    ok, err = await _toggle(chat_id, False)
    if not ok:
        return False, err
    st = await db.get_settings()
    on_at = db.now() + timedelta(minutes=st["auto_on_minutes"]) if st["auto_on_minutes"] > 0 else None
    await db.groups.update_one({"chat_id": chat_id},
                               {"$set": {"protected": False, "on_at": on_at, "off_at": None, "disabled_by": login_id}})
    await db.log("protect_off", by, login_id, chat_id, reason)
    return True, None
