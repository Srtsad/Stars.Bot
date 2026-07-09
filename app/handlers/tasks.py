from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram import Router, F
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery
)
from aiogram.exceptions import TelegramBadRequest

from sqlalchemy import select

from app.database.db import async_session
from app.database.models import Task, User, TaskCompletion


router = Router()

REWARD = Decimal("0.25")

user_task_pos = {}


def now_utc():
    return datetime.now(timezone.utc)


def task_kb(task: Task):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Перейти",
                    url=task.invite_link
                )
            ],
            [
                InlineKeyboardButton(
                    text="Подтвердить",
                    callback_data=f"check_task:{task.id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Пропустить",
                    callback_data=f"skip_task:{task.id}"
                )
            ]
        ]
    )


async def get_tasks(session, user_id: int):
    result = await session.execute(
        select(Task)
        .where(
            Task.status == "active",
            Task.owner_id != user_id
        )
        .order_by(Task.id.desc())
    )

    tasks = result.scalars().all()

    available_tasks = []

    for task in tasks:
        if (task.completed_users or 0) >= (task.max_users or 0):
            continue

        completed_result = await session.execute(
            select(TaskCompletion).where(
                TaskCompletion.task_id == task.id,
                TaskCompletion.user_id == user_id,
                TaskCompletion.status != "cancelled"
            )
        )

        completed = completed_result.scalar_one_or_none()

        if completed:
            continue

        available_tasks.append(task)

    return available_tasks


async def send_one_task(message_or_callback, user_id: int, edit: bool = False):
    async with async_session() as session:
        tasks = await get_tasks(session, user_id)

    if not tasks:
        text = (
            "Сейчас нет доступных заданий.\n\n"
            "Попробуйте позже."
        )

        if edit:
            try:
                return await message_or_callback.message.edit_text(text)
            except TelegramBadRequest:
                return await message_or_callback.message.answer(text)

        return await message_or_callback.answer(text)

    pos = user_task_pos.get(user_id, 0)

    if pos >= len(tasks):
        pos = 0

    task = tasks[pos]
    user_task_pos[user_id] = pos

    reward = task.reward or REWARD

    title = (
        getattr(task, "channel_title", None)
        or getattr(task, "title", None)
        or f"Задание #{task.id}"
    )

    text = (
        "<b>Задание</b>\n\n"
        f"<b>{title}</b>\n\n"
        "Подпишись на канал/чат и нажми «Подтвердить».\n\n"
        f"Вознаграждение: <b>+{reward}⭐</b>"
    )

    if edit:
        try:
            return await message_or_callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=task_kb(task)
            )
        except TelegramBadRequest:
            return await message_or_callback.message.answer(
                text,
                parse_mode="HTML",
                reply_markup=task_kb(task)
            )

    await message_or_callback.answer(
        text,
        parse_mode="HTML",
        reply_markup=task_kb(task)
    )


@router.message(F.text == "Задания")
async def show_tasks(message: Message):
    await send_one_task(
        message_or_callback=message,
        user_id=message.from_user.id
    )


@router.callback_query(F.data.startswith("skip_task:"))
async def skip_task(callback: CallbackQuery):
    user_id = callback.from_user.id

    async with async_session() as session:
        tasks = await get_tasks(session, user_id)

    if not tasks:
        await callback.answer()
        try:
            return await callback.message.edit_text(
                "Сейчас нет доступных заданий.\n\n"
                "Попробуйте позже."
            )
        except TelegramBadRequest:
            return await callback.message.answer(
                "Сейчас нет доступных заданий.\n\n"
                "Попробуйте позже."
            )

    pos = user_task_pos.get(user_id, 0)
    pos += 1

    if pos >= len(tasks):
        pos = 0

    user_task_pos[user_id] = pos

    await send_one_task(
        message_or_callback=callback,
        user_id=user_id,
        edit=True
    )

    await callback.answer("Задание пропущено")


@router.callback_query(F.data.startswith("check_task:"))
async def check_task(callback: CallbackQuery):
    user_id = callback.from_user.id
    task_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        result = await session.execute(
            select(Task).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()

        if task is None:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.status != "active":
            user_task_pos[user_id] = user_task_pos.get(user_id, 0) + 1

            await send_one_task(
                message_or_callback=callback,
                user_id=user_id,
                edit=True
            )

            return await callback.answer(
                "Задание больше недоступно.",
                show_alert=True
            )

        if (task.completed_users or 0) >= (task.max_users or 0):
            user_task_pos[user_id] = user_task_pos.get(user_id, 0) + 1

            await send_one_task(
                message_or_callback=callback,
                user_id=user_id,
                edit=True
            )

            return await callback.answer(
                "Все места уже заняты.",
                show_alert=True
            )

        if task.owner_id == user_id:
            user_task_pos[user_id] = user_task_pos.get(user_id, 0) + 1

            await send_one_task(
                message_or_callback=callback,
                user_id=user_id,
                edit=True
            )

            return await callback.answer(
                "Свои задания выполнять нельзя.",
                show_alert=True
            )

        completed_result = await session.execute(
            select(TaskCompletion).where(
                TaskCompletion.task_id == task.id,
                TaskCompletion.user_id == user_id
            )
        )
        completed = completed_result.scalar_one_or_none()

        if completed and completed.status != "cancelled":
            user_task_pos[user_id] = user_task_pos.get(user_id, 0) + 1

            await send_one_task(
                message_or_callback=callback,
                user_id=user_id,
                edit=True
            )

            return await callback.answer(
                "Ты уже выполнял это задание.",
                show_alert=True
            )

        if completed and completed.status == "cancelled":
            await session.delete(completed)
            await session.flush()

        try:
            member = await callback.bot.get_chat_member(
                chat_id=task.chat_id,
                user_id=user_id
            )

            if member.status not in ("member", "administrator", "creator"):
                return await callback.answer(
                    "Ты ещё не подписался.",
                    show_alert=True
                )

        except TelegramBadRequest:
            return await callback.answer(
                "Не могу проверить подписку. Проверь, что бот есть в канале/чате.",
                show_alert=True
            )

        result = await session.execute(
            select(User).where(User.telegram_id == user_id)
        )
        user = result.scalar_one_or_none()

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        reward = Decimal(str(task.reward or REWARD))

        user.pending_withdraw = Decimal(str(user.pending_withdraw or 0)) + reward

        completion = TaskCompletion(
            task_id=task.id,
            user_id=user_id,
            reward=reward,
            status="frozen",
            freeze_until=now_utc() + timedelta(days=7),
            last_check=now_utc(),
            warning_sent=False,
            warning_until=None
        )

        task.completed_users = (task.completed_users or 0) + 1
        task.spent_budget = Decimal(str(task.spent_budget or 0)) + reward

        session.add(completion)
        await session.commit()

    await callback.answer(
        f"Готово! В конвертацию начислено +{reward}⭐",
        show_alert=True
    )

    user_task_pos[user_id] = user_task_pos.get(user_id, 0) + 1

    await send_one_task(
        message_or_callback=callback,
        user_id=user_id,
        edit=True
    )