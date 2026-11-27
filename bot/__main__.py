import asyncio
import logging
from aiohttp import web
from pyrogram import Client, idle, enums
from . import config, db, protect
from . import handlers_private, handlers_admin, handlers_group, userbot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("guardbot")


async def auto_off_loop():
    """Checks MongoDB every 15s and turns protection back ON when its timer has expired (restart-safe)."""
    while True:
        try:
            async for g in db.groups.find({"protected": False, "on_at": {"$ne": None, "$lte": db.now()}}):
                ok, err = await protect.turn_on(g["chat_id"], None, "auto")
                log.info("auto-on %s -> %s %s", g["chat_id"], ok, err or "")
        except Exception as e:
            log.exception("auto-off loop error: %s", e)
        await asyncio.sleep(15)


async def health_server():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="GuardBot is running"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    log.info("health server on :%s", config.PORT)


async def main():
    await db.init_indexes()
    await handlers_private.STATE.load()
    bot = Client("guardbot", api_id=config.API_ID, api_hash=config.API_HASH, bot_token=config.BOT_TOKEN,
                 parse_mode=enums.ParseMode.HTML, in_memory=True)
    handlers_private.register(bot)
    handlers_admin.register(bot)
    handlers_group.register(bot)
    userbot.register(bot)
    protect.register(bot)

    await health_server()
    await bot.start()
    await userbot.start_saved()
    asyncio.create_task(auto_off_loop())
    me = await bot.get_me()
    log.info("Started as @%s", me.username)
    await idle()
    await bot.stop()
    await userbot.stop_helper()


if __name__ == "__main__":
    asyncio.get_event_loop().run_until_complete(main())
