from datetime import datetime, timezone
from decimal import Decimal

from aiogram import Router, F
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from sqlalchemy import select, func

from app.database.db import async_session
from app.database.models import User, Task, TaskCompletion
from app.utils import emoji

router = Router()


cabinet_kb = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Мои задания",
                callback_data="my_tasks"
            ),
            InlineKeyboardButton(
                text="Создать задание",
                callback_data="create_task"
            ),
        ],
        [
            InlineKeyboardButton(
                text="Пополнить рекламный баланс",
                callback_data="topup_balance"
            ),
        ],
    ]
)


def now_utc():
    return datetime.now(timezone.utc)


def fmt(value):
    if value is None:
        return "0"

    value = Decimal(str(value))

    if value == value.to_integral():
        return str(int(value))

    return str(value.normalize())


async def update_frozen_balance(session, user: User):
    user_id = user.telegram_id

    result = await session.execute(
        select(TaskCompletion).where(
            TaskCompletion.user_id == user_id,
            TaskCompletion.status.in_(["frozen", "warning", "unlocked"])
        )
    )

    completions = result.scalars().all()

    conversion_sum = Decimal("0.00")

    for completion in completions:
        reward = Decimal(str(completion.reward or 0))

        if completion.status in ["frozen", "warning", "unlocked"]:
            conversion_sum += reward

    user.pending_withdraw = conversion_sum

    await session.commit()


@router.message(F.text == "Кабинет")
async def cabinet(message: Message):
    user_id = message.from_user.id

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == user_id)
        )
        user = result.scalar_one_or_none()

        if user is None:
            return await message.answer("Пользователь не найден.")

        await update_frozen_balance(session, user)

        active_tasks = await session.scalar(
            select(func.count(Task.id)).where(
                Task.owner_id == user_id,
                Task.status == "active"
            )
        )

        paused_tasks = await session.scalar(
            select(func.count(Task.id)).where(
                Task.owner_id == user_id,
                Task.status == "paused"
            )
        )

        all_tasks = await session.scalar(
            select(func.count(Task.id)).where(
                Task.owner_id == user_id,
                Task.status != "deleted"
            )
        )

        completed_total = await session.scalar(
            select(func.count(TaskCompletion.id)).where(
                TaskCompletion.user_id == user_id,
                TaskCompletion.status.in_(["frozen", "warning", "unlocked", "approved"])
            )
        )

        balance = Decimal(str(user.balance or 0))
        ad_balance = Decimal(str(user.ad_balance or 0))
        conversion = Decimal(str(user.pending_withdraw or 0))
        total_withdrawn = Decimal(str(user.total_withdrawn or 0))

    total_balance = balance + ad_balance + conversion

    # Оборот за всё время: всё, что сейчас есть + всё, что уже вывели
    total_income = total_balance + total_withdrawn

    name = message.from_user.full_name
    user_link = f'<a href="tg://user?id={user_id}">{name}</a>'

    text = (
        f"{user_link}, <b>Ваш кабинет</b>\n\n"

        f"<blockquote>"
        f"{emoji.s12} <b>Мой ID:</b> <code>{user_id}</code>"
        f"</blockquote>\n\n"

        f"<b>{emoji.s13} Поступления</b>\n"
        f"<blockquote>"
        f"{emoji.s14} Доступный баланс: <b>{fmt(balance)}</b>\n"
        f"{emoji.s15} Рекламный баланс: <b>{fmt(ad_balance)}</b>\n"
        f"{emoji.s16} Конвертация: <b>{fmt(conversion)}</b>\n"
        f"{emoji.s17} Общий баланс: <b>{fmt(total_balance)}</b>\n"
        f"{emoji.s18} Всего поступлений: <b>{fmt(total_income)}</b>"
        f"</blockquote>\n\n"

        f"<b>{emoji.s19} Задания</b>\n"
        f"<blockquote>"
        f"{emoji.s20} Активные: <b>{active_tasks or 0}</b>\n"
        f"{emoji.s21} На паузе: <b>{paused_tasks or 0}</b>\n"
        f"{emoji.s22} Всего создано: <b>{all_tasks or 0}</b>\n"
        f"{emoji.s23} Всего выполнено: <b>{completed_total or 0}</b>"
        f"</blockquote>"
    )

    await message.answer(
        text,
        parse_mode="HTML",
        reply_markup=cabinet_kb
    )