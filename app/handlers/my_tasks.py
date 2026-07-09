from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.exceptions import TelegramBadRequest

from sqlalchemy import select
from datetime import datetime, timezone

from app.database.db import async_session
from app.database.models import Task, User
from decimal import Decimal

router = Router()

DELETE_PENALTY = 10


# =========================
# TIME HELPERS
# =========================

def now_utc():
    return datetime.now(timezone.utc)


def make_aware(dt):
    if dt is None:
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)

    return dt


def format_time_left(expires_at):
    expires_at = make_aware(expires_at)

    if not expires_at:
        return "не указано"

    diff = expires_at - now_utc()

    if diff.total_seconds() <= 0:
        return "истекло"

    total_minutes = int(diff.total_seconds() // 60)
    hours = total_minutes // 60
    minutes = total_minutes % 60

    if hours > 0:
        return f"{hours} ч. {minutes} мин."

    return f"{minutes} мин."


def task_age_less_24h(task):
    created_at = make_aware(getattr(task, "created_at", None))

    if not created_at:
        return False

    return (now_utc() - created_at).total_seconds() < 24 * 60 * 60


# =========================
# STATUSES
# =========================

def get_status(status: str):
    if status == "active":
        return "Активно"
    if status == "paused":
        return "Пауза"
    if status == "finished":
        return "Завершено"
    if status == "expired":
        return "Истекло"
    if status == "deleted":
        return "Удалено"

    return status or "Неизвестно"


# =========================
# KEYBOARD
# =========================

def task_kb(task_id: int, status: str, page: int, total: int):
    keyboard = []

    controls = []

    if status == "active":
        controls.append(
            InlineKeyboardButton(
                text="Пауза",
                callback_data=f"pause_task:{task_id}:{page}"
            )
        )

    elif status == "paused":
        controls.append(
            InlineKeyboardButton(
                text="Запустить",
                callback_data=f"resume_task:{task_id}:{page}"
            )
        )

    controls.append(
        InlineKeyboardButton(
            text="Удалить",
            callback_data=f"delete_task:{task_id}:{page}"
        )
    )

    keyboard.append(controls)

    nav = []

    nav.append(
        InlineKeyboardButton(
            text="⬅️",
            callback_data=f"my_tasks_page:{page - 1 if page > 0 else total - 1}"
        )
    )

    nav.append(
        InlineKeyboardButton(
            text=f"{page + 1}/{total}",
            callback_data="none"
        )
    )

    nav.append(
        InlineKeyboardButton(
            text="➡️",
            callback_data=f"my_tasks_page:{page + 1 if page < total - 1 else 0}"
        )
    )

    keyboard.append(nav)

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


# =========================
# TEXT
# =========================

def task_text(task: Task, page: int, total: int):
    status = get_status(task.status)

    max_users = getattr(task, "max_users", 0) or 0
    completed_users = getattr(task, "completed_users", 0) or 0
    left_users = max(max_users - completed_users, 0)

    reward = getattr(task, "reward", 0) or 0
    total_budget = getattr(task, "total_budget", 0) or 0
    spent_budget = getattr(task, "spent_budget", 0) or 0

    title = (
        getattr(task, "title", None)
        or getattr(task, "channel_title", None)
        or f"Задание #{task.id}"
    )

    time_left = format_time_left(getattr(task, "expires_at", None))

    penalty_text = "Да" if task_age_less_24h(task) else "Нет"

    return (
        f"<b>Мои задания</b>\n"
        f"Задание: <b>{page + 1}/{total}</b>\n\n"

        f"<b>{title}</b>\n"
        f"ID: <code>{task.id}</code>\n\n"

        f"Статус: <b>{status}</b>\n"
        f"Осталось времени: <b>{time_left}</b>\n\n"

        f"Выполнено: <b>{completed_users}/{max_users}</b>\n"
        f"Осталось мест: <b>{left_users}</b>\n\n"

        f"Награда за человека: <b>{reward}⭐</b>\n"
        f"Бюджет: <b>{total_budget}⭐</b>\n"
        f"Потрачено: <b>{spent_budget}⭐</b>\n\n"

        f"Штраф при удалении: <b>{penalty_text}</b>\n"
        f"Если заданию меньше 24 часов — списывается <b>{DELETE_PENALTY}⭐</b>."
    )


# =========================
# DB HELPERS
# =========================

async def get_user_tasks(user_id: int):
    async with async_session() as session:
        result = await session.execute(
            select(Task)
            .where(
                Task.owner_id == user_id,
                Task.status != "deleted"
            )
            .order_by(Task.id.desc())
        )

        return result.scalars().all()


async def render_tasks(callback: CallbackQuery, page: int = 0, edit: bool = True):
    tasks = await get_user_tasks(callback.from_user.id)

    if not tasks:
        text = "У вас пока нет созданных заданий."

        if edit:
            try:
                await callback.message.edit_text(text)
            except TelegramBadRequest:
                await callback.message.answer(text)
        else:
            await callback.message.answer(text)

        return

    total = len(tasks)

    if page < 0:
        page = total - 1

    if page >= total:
        page = 0

    task = tasks[page]

    text = task_text(task, page, total)
    kb = task_kb(task.id, task.status, page, total)

    if edit:
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=kb
            )
        except TelegramBadRequest:
            await callback.message.answer(
                text,
                parse_mode="HTML",
                reply_markup=kb
            )
    else:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=kb
        )


# =========================
# MY TASKS
# =========================

@router.callback_query(F.data == "my_tasks")
async def my_tasks(callback: CallbackQuery):
    await render_tasks(callback, page=0, edit=False)
    await callback.answer()


# =========================
# PAGES
# =========================

@router.callback_query(F.data.startswith("my_tasks_page:"))
async def my_tasks_page(callback: CallbackQuery):
    page = int(callback.data.split(":")[1])

    await render_tasks(callback, page=page, edit=True)
    await callback.answer()


# =========================
# EMPTY BUTTON
# =========================

@router.callback_query(F.data == "none")
async def none_callback(callback: CallbackQuery):
    await callback.answer()


# =========================
# PAUSE
# =========================

@router.callback_query(F.data.startswith("pause_task:"))
async def pause_task(callback: CallbackQuery):
    parts = callback.data.split(":")
    task_id = int(parts[1])
    page = int(parts[2]) if len(parts) > 2 else 0

    async with async_session() as session:
        result = await session.execute(
            select(Task).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()

        if not task:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.owner_id != callback.from_user.id:
            return await callback.answer(
                "Это не ваше задание.",
                show_alert=True
            )

        if task.status == "deleted":
            return await callback.answer(
                "Задание уже удалено.",
                show_alert=True
            )

        if task.status != "active":
            return await callback.answer(
                "На паузу можно поставить только активное задание.",
                show_alert=True
            )

        task.status = "paused"
        await session.commit()

    await render_tasks(callback, page=page, edit=True)
    await callback.answer("Задание поставлено на паузу.")


# =========================
# RESUME
# =========================

@router.callback_query(F.data.startswith("resume_task:"))
async def resume_task(callback: CallbackQuery):
    parts = callback.data.split(":")
    task_id = int(parts[1])
    page = int(parts[2]) if len(parts) > 2 else 0

    async with async_session() as session:
        result = await session.execute(
            select(Task).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()

        if not task:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.owner_id != callback.from_user.id:
            return await callback.answer(
                "Это не ваше задание.",
                show_alert=True
            )

        if task.status == "deleted":
            return await callback.answer(
                "Задание уже удалено.",
                show_alert=True
            )

        if task.status != "paused":
            return await callback.answer(
                "Запустить можно только задание на паузе.",
                show_alert=True
            )

        expires_at = make_aware(getattr(task, "expires_at", None))

        if expires_at and expires_at <= now_utc():
            task.status = "expired"
            await session.commit()

            return await callback.answer(
                "Задание уже истекло.",
                show_alert=True
            )

        task.status = "active"
        await session.commit()

    await render_tasks(callback, page=page, edit=True)
    await callback.answer("Задание снова активно.")


# =========================
# DELETE
# =========================

@router.callback_query(F.data.startswith("delete_task:"))
async def delete_task(callback: CallbackQuery):
    parts = callback.data.split(":")
    task_id = int(parts[1])
    page = int(parts[2]) if len(parts) > 2 else 0

    penalty_taken = False

    async with async_session() as session:
        result = await session.execute(
            select(Task).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()

        if not task:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.owner_id != callback.from_user.id:
            return await callback.answer(
                "Это не ваше задание.",
                show_alert=True
            )

        if task.status == "deleted":
            return await callback.answer(
                "Задание уже удалено.",
                show_alert=True
            )

        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

        refund = Decimal("0.00")
        penalty = Decimal("0.00")

        total_budget = Decimal(str(task.total_budget or 0))
        spent_budget = Decimal(str(task.spent_budget or 0))

        remaining_budget = max(
            Decimal("0.00"),
            total_budget - spent_budget
        )

        if task_age_less_24h(task):
            penalty = Decimal(str(DELETE_PENALTY))
            penalty_taken = True

        refund = max(
            Decimal("0.00"),
            remaining_budget - penalty
        )

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        if refund > 0:
            user.ad_balance += refund

        task.status = "deleted"

        await session.commit()

    await render_tasks(callback, page=page, edit=True)

    if penalty_taken:
        await callback.answer(
            f"Задание удалено. Списано {DELETE_PENALTY}⭐.",
            show_alert=True
        )
    else:
        await callback.answer("Задание удалено.")