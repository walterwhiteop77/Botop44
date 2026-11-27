"""Turning Telegram's 'Restrict saving content' (protected content) on/off for a group."""
import asyncio
import logging
from datetime import timedelta
from pyrogram import Client
from pyrogram.errors import ChatNotModified, PeerIdInvalid, ChannelInvalid
from . import db

log = logging.getLogger("protect")
_clients: dict[str, Client | None] = {"bot": None, "user": None}
_locks: dict[int, asyncio.Lock] = {}


def get_lock(chat_id: int) -> asyncio.Lock:
    lock = _locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _locks[chat_id] = lock
    return lock


def register(bot: Client, user: Client | None = None):
    _clients["bot"] = bot
    _clients["user"] = user


def set_user(user: Client | None):
    _clients["user"] = user


def _is_peer_error(exc: Exception) -> bool:
    if isinstance(exc, (PeerIdInvalid, ChannelInvalid)):
        return True
    msg = str(exc).lower()
    return "peer id invalid" in msg or "peer_id_invalid" in msg or "channel_invalid" in msg


async def _try_set(client: Client, chat_id: int, enabled: bool):
    try:
        await client.set_chat_protected_content(chat_id, enabled)
        return True, None
    except ChatNotModified:
        # Telegram already matches the requested state — treat as success so DB stays synced.
        return True, None


async def _toggle(chat_id: int, enabled: bool) -> tuple[bool, str | None]:
    errors = []
    for key in ("user", "bot"):  # helper account first (bots are usually refused by Telegram)
        c = _clients[key]
        if not c:
            continue
        try:
            ok, err = await _try_set(c, chat_id, enabled)
            if ok:
                return True, None
        except Exception as e:
            if key == "user" and _is_peer_error(e):
                # In-memory userbot session may not have cached this peer's access_hash after restart.
                try:
                    from . import userbot
                    await userbot.refresh_peer(chat_id, _clients.get("bot"))
                    ok, err = await _try_set(c, chat_id, enabled)
                    if ok:
                        return True, None
                except Exception as retry_err:
                    e = retry_err
            errors.append(f"{key}: {e}")
            log.warning("toggle via %s failed for %s: %s", key, chat_id, e)
    tip = "\nTip: log in a helper account in /userbot and tap 'Add helper as admin in all groups'."
    return False, (" | ".join(errors) or "no active client") + tip


async def sync_status(chat_id: int) -> bool | None:
    """Fetch live has_protected_content from Telegram and sync MongoDB if readable."""
    for key in ("user", "bot"):
        c = _clients[key]
        if not c:
            continue
        try:
            chat = await c.get_chat(chat_id)
            if chat and chat.has_protected_content is not None:
                val = bool(chat.has_protected_content)
                update = {"protected": val}
                if chat.title:
                    update["title"] = chat.title
                if val:
                    update["on_at"] = None
                await db.groups.update_one({"chat_id": chat_id}, {"$set": update})
                return val
        except Exception as e:
            log.debug("sync_status via %s skipped for %s: %s", key, chat_id, e)
    return None


async def turn_on(chat_id: int, by, login_id: str | None) -> tuple[bool, str | None]:
    ok, err = await _toggle(chat_id, True)
    if not ok:
        return False, err
    await db.groups.update_one(
        {"chat_id": chat_id},
        {
            "$set": {
                "protected": True,
                "on_at": None,
                "off_at": None,
                "enabled_by": login_id,
                "auto_on_fail_count": 0,
                "auto_on_next_try": None,
            }
        },
    )
    await db.log("protect_on", by, login_id, chat_id)
    return True, None


async def turn_off(chat_id: int, by, login_id: str | None, reason: str = "manual") -> tuple[bool, str | None]:
    ok, err = await _toggle(chat_id, False)
    if not ok:
        return False, err
    st = await db.get_settings()
    mins = int(st.get("auto_on_minutes", 0) or 0)
    on_at = db.now() + timedelta(minutes=mins) if mins > 0 else None
    await db.groups.update_one(
        {"chat_id": chat_id},
        {
            "$set": {
                "protected": False,
                "on_at": on_at,
                "off_at": None,
                "disabled_by": login_id,
                "auto_on_fail_count": 0,
                "auto_on_next_try": None,
            }
        },
    )
    await db.log("protect_off", by, login_id, chat_id, reason)
    return True, None
