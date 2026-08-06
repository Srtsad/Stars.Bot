from __future__ import annotations

import asyncio
import logging

from datetime import (
    date,
    datetime,
    timedelta,
)
from decimal import Decimal

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from sqlalchemy import select, text, update

from app.database.db import async_session
from app.database.models import User


logger = logging.getLogger(
    "daily_coin_reward"
)


# =========================
# CONFIG
# =========================

DAILY_COIN_REWARD = Decimal(
    "10000.00"
)

# Выдача каждый день в 00:05 по локальному времени Windows
REWARD_HOUR = 0
REWARD_MINUTE = 5

# Задержка между сообщениями,
# чтобы не упираться в лимиты Telegram
SEND_DELAY_SECONDS = 0.05


# =========================
# DATABASE TABLE
# =========================

CREATE_DAILY_REWARD_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS daily_coin_distributions (
    reward_date DATE PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


# =========================
# HELPERS
# =========================

def today_local() -> date:
    return datetime.now().date()


def seconds_until_next_reward() -> float:
    now = datetime.now()

    next_run = now.replace(
        hour=REWARD_HOUR,
        minute=REWARD_MINUTE,
        second=0,
        microsecond=0,
    )

    if next_run <= now:
        next_run += timedelta(
            days=1
        )

    return max(
        (
            next_run - now
        ).total_seconds(),
        1.0,
    )


async def ensure_daily_reward_table():
    async with async_session() as session:
        await session.execute(
            text(
                CREATE_DAILY_REWARD_TABLE_SQL
            )
        )

        await session.commit()


async def reserve_reward_day(
    reward_date: date,
) -> bool:
    """
    Возвращает True только одному процессу.
    Повторный запуск в тот же день не выдаст Coins снова.
    """

    async with async_session() as session:
        result = await session.execute(
            text(
                """
                INSERT INTO daily_coin_distributions (
                    reward_date
                )
                VALUES (
                    :reward_date
                )
                ON CONFLICT (
                    reward_date
                )
                DO NOTHING
                RETURNING reward_date
                """
            ),
            {
                "reward_date": reward_date,
            },
        )

        inserted = (
            result.scalar_one_or_none()
            is not None
        )

        await session.commit()

        return inserted


async def remove_reward_day(
    reward_date: date,
):
    """
    Если начисление в БД упало с ошибкой,
    освобождаем дату для повторной попытки.
    """

    async with async_session() as session:
        await session.execute(
            text(
                """
                DELETE FROM daily_coin_distributions
                WHERE reward_date = :reward_date
                """
            ),
            {
                "reward_date": reward_date,
            },
        )

        await session.commit()


# =========================
# COIN DISTRIBUTION
# =========================

async def credit_daily_coins() -> list[int]:
    """
    Начисляет Coins всем пользователям
    и возвращает список Telegram ID.
    """

    async with async_session() as session:
        user_ids = list(
            (
                await session.execute(
                    select(
                        User.telegram_id
                    )
                    .where(
                        User.telegram_id.is_not(
                            None
                        )
                    )
                )
            ).scalars().all()
        )

        if not user_ids:
            return []

        await session.execute(
            update(User).values(
                coin_balance=(
                    User.coin_balance
                    + DAILY_COIN_REWARD
                )
            )
        )

        await session.commit()

        return user_ids


async def send_reward_message(
    bot: Bot,
    user_id: int,
) -> bool:
    text_message = (
        "<b>🎁 Ежедневная раздача Coins!</b>\n\n"
        "На ваш баланс начислено:\n"
        "<b>+10 000 Coins 🪙</b>\n\n"
        "Возвращайтесь завтра за новой наградой!"
    )

    while True:
        try:
            await bot.send_message(
                chat_id=user_id,
                text=text_message,
                parse_mode="HTML",
            )

            return True

        except TelegramRetryAfter as error:
            await asyncio.sleep(
                float(
                    error.retry_after
                )
                + 1.0
            )

        except (
            TelegramForbiddenError,
            TelegramBadRequest,
        ):
            return False

        except Exception:
            logger.exception(
                "Не удалось отправить ежедневную "
                "награду пользователю %s",
                user_id,
            )

            return False


async def notify_users(
    bot: Bot,
    user_ids: list[int],
) -> tuple[int, int]:
    sent_count = 0
    failed_count = 0

    for user_id in user_ids:
        sent = await send_reward_message(
            bot=bot,
            user_id=user_id,
        )

        if sent:
            sent_count += 1
        else:
            failed_count += 1

        await asyncio.sleep(
            SEND_DELAY_SECONDS
        )

    return (
        sent_count,
        failed_count,
    )


async def run_daily_distribution(
    bot: Bot,
) -> bool:
    reward_date = today_local()

    reserved = await reserve_reward_day(
        reward_date
    )

    if not reserved:
        logger.info(
            "Ежедневные Coins за %s "
            "уже были выданы",
            reward_date,
        )

        return False

    try:
        user_ids = await credit_daily_coins()

    except Exception:
        await remove_reward_day(
            reward_date
        )

        logger.exception(
            "Ошибка начисления ежедневных Coins"
        )

        return False

    sent_count, failed_count = (
        await notify_users(
            bot=bot,
            user_ids=user_ids,
        )
    )

    logger.info(
        "Ежедневная выдача завершена: "
        "дата=%s, начислено=%s, "
        "уведомлено=%s, ошибок=%s",
        reward_date,
        len(user_ids),
        sent_count,
        failed_count,
    )

    return True


# =========================
# BACKGROUND LOOP
# =========================

async def daily_coin_reward_worker(
    bot: Bot,
):
    await ensure_daily_reward_table()

    # При запуске проверяем, была ли уже
    # выдача сегодня. Если нет — выдаём сразу.
    await run_daily_distribution(
        bot
    )

    while True:
        try:
            await asyncio.sleep(
                seconds_until_next_reward()
            )

            await run_daily_distribution(
                bot
            )

        except asyncio.CancelledError:
            logger.info(
                "Daily coin reward worker stopped"
            )

            raise

        except Exception:
            logger.exception(
                "Ошибка фонового обработчика "
                "ежедневных Coins"
            )

            await asyncio.sleep(
                60
            )