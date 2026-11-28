import asyncio
import logging
from datetime import timedelta
from aiohttp import web
from pyrogram import Client, idle, enums
from . import config, db, protect
from . import handlers_private, handlers_admin, handlers_group, userbot, payments, support

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("guardbot")


async def auto_on_loop():
    """Checks MongoDB every 15s and turns protection back ON when its timer has expired (restart-safe)."""
    while True:
        try:
            now = db.now()
            query = {
                "active": True,
                "protected": False,
                "on_at": {"$ne": None, "$lte": now},
                "$or": [
                    {"auto_on_next_try": None},
                    {"auto_on_next_try": {"$exists": False}},
                    {"auto_on_next_try": {"$lte": now}},
                ],
            }
            async for g in db.groups.find(query):
                cid = g["chat_id"]
                async with protect.get_lock(cid):
                    ok, err = await protect.turn_on(cid, None, "auto")
                if ok:
                    log.info("auto-on %s -> OK", cid)
                else:
                    fails = int(g.get("auto_on_fail_count", 0) or 0) + 1
                    delay_secs = min(30 * (2 ** (fails - 1)), 600)
                    await db.groups.update_one(
                        {"chat_id": cid},
                        {
                            "$set": {
                                "auto_on_fail_count": fails,
                                "auto_on_next_try": db.now() + timedelta(seconds=delay_secs),
                            }
                        },
                    )
                    if fails in (1, 5):
                        await db.log("auto_on_fail", None, "auto", cid, str(err)[:200])
                    log.warning("auto-on %s failed (%dx, retry in %ss): %s", cid, fails, delay_secs, err)
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.exception("auto-on loop error: %s", e)
        await asyncio.sleep(15)


async def subscription_loop(bot: Client):
    """Analyzes active subscriptions every 60s: sends 24h expiry reminders and removes expired members."""
    while True:
        try:
            await payments.check_expired_subscriptions(bot)
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.exception("subscription loop error: %s", e)
        await asyncio.sleep(60)


# Backward-compatible alias
auto_off_loop = auto_on_loop


async def health_server():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="GuardBot is running"))
    app.router.add_get("/health", lambda r: web.Response(text="OK"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    log.info("health server on :%s", config.PORT)
    return runner


async def main():
    await db.init_indexes()
    await db.ensure_default_plans()
    await db.ensure_default_courses()
    await handlers_private.STATE.load()
    bot = Client(
        "guardbot",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        bot_token=config.BOT_TOKEN,
        parse_mode=enums.ParseMode.HTML,
        in_memory=True,
    )
    handlers_private.register(bot)
    handlers_admin.register(bot)
    handlers_group.register(bot)
    userbot.register(bot)
    payments.register(bot)
    support.register(bot)
    protect.register(bot)

    runner = await health_server()
    await bot.start()
    await userbot.start_saved()
    bg_auto_on = asyncio.create_task(auto_on_loop())
    bg_subs = asyncio.create_task(subscription_loop(bot))
    me = await bot.get_me()
    log.info("Started as @%s", me.username)
    try:
        await idle()
    finally:
        for task in (bg_auto_on, bg_subs):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await bot.stop()
        await userbot.stop_helper()
        await runner.cleanup()


if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    finally:
        loop.close()
