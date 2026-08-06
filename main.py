import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.config import BOT_TOKEN
from app.database.db import engine
from app.database.models import Base


# =========================
# DATABASE MODELS
# =========================

from app.database import checks_models
from app.database import op_models
from app.database import promo_models
from app.database import referral_models


# =========================
# ОСНОВНЫЕ HANDLERS
# =========================

from app.handlers.start import router as start_router
from app.handlers.admin import router as admin_router
from app.handlers.add_sub import router as join_router
from app.handlers.cabinet import router as cabinet_router


# =========================
# STARS TASKS
# =========================

from app.handlers.create_task import router as create_task_router
from app.handlers.my_tasks import router as my_tasks_router
from app.handlers.tasks import router as tasks_router


# =========================
# COINS TASKS
# =========================

from app.handlers.advertise import router as advertise_router
from app.handlers.create_coin_task import router as create_coin_task_router


# =========================
# CHECKS
# =========================

from app.handlers.checks import router as checks_router


# =========================
# PROMO
# =========================

from app.handlers.promo import router as promo_router


# =========================
# PARTNERSHIP / REFERRALS
# =========================

from app.handlers.partnership import (
    router as partnership_router,
)


# =========================
# ОБЯЗАТЕЛЬНАЯ ПОДПИСКА
# =========================

from app.handlers.op import (
    router as op_router,
    op_expiration_checker,
)

from app.handlers.op_connected_bots import (
    router as op_connected_bots_router,
)


# =========================
# РЕКЛАМНАЯ РАССЫЛКА
# =========================

from app.handlers.ad_broadcast import (
    router as ad_broadcast_router,
)


# =========================
# БАЛАНС / ПОПОЛНЕНИЕ
# =========================

from app.handlers.topup_balance import (
    router as topup_router,
)


# =========================
# FREEZE CHECKER
# =========================

from app.handlers.freeze_checker import (
    router as freeze_router,
    freeze_checker,
)


# =========================
# DAILY COINS
# =========================

from app.handlers.daily_coin_reward import (
    daily_coin_reward_worker,
)


# =========================
# ДРУГИЕ HANDLERS
# =========================

from app.handlers import task_join_requests
from app.handlers import withdraw

from app.handlers.bonus_games import (
    router as bonus_games_router,
)


# =========================
# DATABASE INIT
# =========================

async def create_tables():
    async with engine.begin() as connection:
        await connection.run_sync(
            Base.metadata.create_all
        )


# =========================
# BACKGROUND TASK WRAPPER
# =========================

def start_background_task(
    coroutine,
    name: str,
):
    task = asyncio.create_task(
        coroutine,
        name=name,
    )

    def handle_result(
        completed_task: asyncio.Task,
    ):
        try:
            completed_task.result()

        except asyncio.CancelledError:
            logging.info(
                "Background task cancelled: %s",
                name,
            )

        except Exception:
            logging.exception(
                "Background task crashed: %s",
                name,
            )

    task.add_done_callback(
        handle_result
    )

    return task


# =========================
# MAIN
# =========================

async def main():
    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s | "
            "%(levelname)s | "
            "%(name)s | "
            "%(message)s"
        ),
    )

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        ),
    )

    dispatcher = Dispatcher()

    # =========================
    # ROUTERS
    # =========================

    # Промокоды
    dispatcher.include_router(
        promo_router
    )

    # Рекламная рассылка
    dispatcher.include_router(
        ad_broadcast_router
    )

    # Партнёрство и рефералы
    dispatcher.include_router(
        partnership_router
    )

    # Подключённые боты
    dispatcher.include_router(
        op_connected_bots_router
    )

    # Обязательная подписка
    dispatcher.include_router(
        op_router
    )

    # Coins-чеки
    dispatcher.include_router(
        checks_router
    )

    # Выбор рекламы
    dispatcher.include_router(
        advertise_router
    )

    # Кабинет
    dispatcher.include_router(
        cabinet_router
    )

    # Создание Stars-заданий
    dispatcher.include_router(
        create_task_router
    )

    # Создание Coins-заданий
    dispatcher.include_router(
        create_coin_task_router
    )

    # Бонусы и игры
    dispatcher.include_router(
        bonus_games_router
    )

    # Вывод Stars
    dispatcher.include_router(
        withdraw.router
    )

    # Заморозка наград
    dispatcher.include_router(
        freeze_router
    )

    # Заявки на вступление
    dispatcher.include_router(
        task_join_requests.router
    )

    # Лента заданий
    dispatcher.include_router(
        tasks_router
    )

    # Мои задания
    dispatcher.include_router(
        my_tasks_router
    )

    # Пополнение баланса
    dispatcher.include_router(
        topup_router
    )

    # /start и deep-link обработчики
    dispatcher.include_router(
        start_router
    )

    # Админ-панель
    dispatcher.include_router(
        admin_router
    )

    # Обязательные подписки при запуске
    dispatcher.include_router(
        join_router
    )

    # =========================
    # DATABASE
    # =========================

    await create_tables()

    # =========================
    # BACKGROUND TASKS
    # =========================

    background_tasks = [
        start_background_task(
            freeze_checker(bot),
            "freeze_checker",
        ),

        start_background_task(
            withdraw.daily_withdraw_notify(bot),
            "daily_withdraw_notify",
        ),

        start_background_task(
            op_expiration_checker(bot),
            "op_expiration_checker",
        ),

        start_background_task(
            daily_coin_reward_worker(bot),
            "daily_coin_reward",
        ),
    ]

    print("=" * 50)
    print("🤖 BOT STARTED SUCCESSFULLY")
    print("✅ PROMO SYSTEM STARTED")
    print("✅ PARTNERSHIP SYSTEM STARTED")
    print("✅ REFERRAL SYSTEM STARTED")
    print("✅ CHECKS SYSTEM STARTED")
    print("✅ OP SYSTEM STARTED")
    print("✅ BROADCAST SYSTEM STARTED")
    print("✅ DAILY COINS SYSTEM STARTED")
    print("=" * 50)

    try:
        await dispatcher.start_polling(
            bot,
            allowed_updates=(
                dispatcher.resolve_used_update_types()
            ),
        )

    finally:
        for task in background_tasks:
            task.cancel()

        await asyncio.gather(
            *background_tasks,
            return_exceptions=True,
        )

        await bot.session.close()

        await engine.dispose()

        logging.info(
            "Bot stopped correctly"
        )


# =========================
# START
# =========================

if __name__ == "__main__":
    try:
        asyncio.run(
            main()
        )

    except KeyboardInterrupt:
        print("\n🛑 BOT STOPPED")