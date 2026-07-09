import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.config import BOT_TOKEN
from app.database.db import engine
from app.database.models import Base

# handlers
from app.handlers.start import router as start_router
from app.handlers.admin import router as admin_router
from app.handlers.add_sub import router as join_router
from app.handlers.cabinet import router as cabinet_router
from app.handlers.create_task import router as create_task_router
from app.handlers.my_tasks import router as my_tasks_router
from app.handlers.tasks import router as tasks_router
from app.handlers.topup_balance import router as topup_router
from app.handlers.check_task import router as check_task_router
from app.handlers.freeze_checker import router as freeze_router
from app.handlers.freeze_checker import freeze_checker
from app.handlers import task_join_requests
from app.handlers import withdraw
from app.handlers.bonus_games import router as bonus_games_router
from app.handlers.earn_stars import router as earn_stars_router

# ---------------- DB INIT ----------------
async def create_tables():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


# ---------------- MAIN ----------------
async def main():
    logging.basicConfig(level=logging.INFO)

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )

    dp = Dispatcher()

    # routers
    dp.include_router(earn_stars_router)
    dp.include_router(cabinet_router)
    dp.include_router(check_task_router)
    dp.include_router(bonus_games_router)
    dp.include_router(withdraw.router)
    dp.include_router(create_task_router)
    dp.include_router(freeze_router)
    dp.include_router(task_join_requests.router)
    dp.include_router(tasks_router)
    dp.include_router(my_tasks_router)
    dp.include_router(topup_router)
    dp.include_router(start_router)
    dp.include_router(admin_router)
    dp.include_router(join_router)

    # create DB
    await create_tables()

    print("=" * 40)
    print("🤖 BOT STARTED SUCCESSFULLY")
    print("=" * 40)

    asyncio.create_task(freeze_checker(bot))
    asyncio.create_task(withdraw.daily_withdraw_notify(bot))

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())