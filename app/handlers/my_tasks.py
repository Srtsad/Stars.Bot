from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from html import escape
from app.utils import emoji
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from sqlalchemy import func, select

from app.database.db import async_session
from app.database.models import CoinTask, Task, User


router = Router()


# =========================
# НАСТРОЙКИ
# =========================

REFUND_PERCENT = Decimal("0.85")

TYPE_STARS = "stars"
TYPE_COINS = "coins"

STATUS_ACTIVE = "active"
STATUS_PAUSED = "paused"
STATUS_FINISHED = "finished"
STATUS_EXPIRED = "expired"
STATUS_DELETED = "deleted"

ALLOWED_STATUSES = {
    STATUS_ACTIVE,
    STATUS_PAUSED,
    STATUS_FINISHED,
    STATUS_EXPIRED,
    STATUS_DELETED,
}


# =========================
# DECIMAL HELPERS
# =========================

def to_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0.00")

    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0.00")


def money(value) -> str:
    number = to_decimal(value).quantize(
        Decimal("0.01"),
        rounding=ROUND_DOWN
    )

    text = format(number, "f")

    if "." in text:
        text = text.rstrip("0").rstrip(".")

    return text or "0"


def calculate_total_budget(task) -> Decimal:
    """
    Получает общий бюджет задания.

    Если total_budget отсутствует или равен 0,
    рассчитывает бюджет как reward * max_users.
    """

    total_budget = to_decimal(
        getattr(task, "total_budget", None)
    )

    if total_budget > 0:
        return total_budget

    reward = to_decimal(
        getattr(task, "reward", 0)
    )

    max_users = int(
        getattr(task, "max_users", 0) or 0
    )

    return reward * Decimal(max_users)


def calculate_spent_budget(task) -> Decimal:
    """
    Получает потраченный бюджет.

    Если spent_budget отсутствует или равен 0,
    рассчитывает как reward * completed_users.
    """

    spent_budget = to_decimal(
        getattr(task, "spent_budget", None)
    )

    if spent_budget > 0:
        return spent_budget

    reward = to_decimal(
        getattr(task, "reward", 0)
    )

    completed_users = int(
        getattr(task, "completed_users", 0) or 0
    )

    return reward * Decimal(completed_users)


def calculate_remaining_budget(task) -> Decimal:
    total_budget = calculate_total_budget(task)
    spent_budget = calculate_spent_budget(task)

    return max(
        Decimal("0.00"),
        total_budget - spent_budget
    )


def calculate_refund(task) -> Decimal:
    """
    При удалении возвращается 85% оставшегося бюджета.
    """

    remaining_budget = calculate_remaining_budget(task)

    refund = remaining_budget * REFUND_PERCENT

    return refund.quantize(
        Decimal("0.01"),
        rounding=ROUND_DOWN
    )


# =========================
# НАЗВАНИЯ
# =========================

def task_type_name(task_type: str) -> str:
    if task_type == TYPE_COINS:
        return "Coins"

    return "Stars"


def currency_symbol(task_type: str) -> str:
    if task_type == TYPE_COINS:
        return "Coins"

    return "⭐"


def status_name(status: str) -> str:
    statuses = {
        STATUS_ACTIVE: "Активно",
        STATUS_PAUSED: "На паузе",
        STATUS_FINISHED: "Завершено",
        STATUS_EXPIRED: "Истекло",
        STATUS_DELETED: "Удалено",
    }

    return statuses.get(
        status,
        status or "Неизвестно"
    )


def status_icon(status: str) -> str:
    icons = {
        STATUS_ACTIVE: "🟢",
        STATUS_PAUSED: "⏸",
        STATUS_FINISHED: "✅",
        STATUS_EXPIRED: "⌛",
        STATUS_DELETED: "🗑",
    }

    return icons.get(status, "📋")


def task_model(task_type: str):
    if task_type == TYPE_COINS:
        return CoinTask

    return Task


# =========================
# TASK HELPERS
# =========================

def get_task_title(task) -> str:
    title = (
        getattr(task, "title", None)
        or getattr(task, "channel_title", None)
        or getattr(task, "channel_username", None)
        or f"Задание #{task.id}"
    )

    return escape(str(title))


def get_task_link(task) -> str | None:
    link = getattr(task, "invite_link", None)

    if link:
        return str(link)

    username = getattr(
        task,
        "channel_username",
        None
    )

    if username:
        username = str(username).lstrip("@")
        return f"https://t.me/{username}"

    return None


def is_task_completed(task) -> bool:
    max_users = int(
        getattr(task, "max_users", 0) or 0
    )

    completed_users = int(
        getattr(task, "completed_users", 0) or 0
    )

    return (
        max_users > 0
        and completed_users >= max_users
    )


# =========================
# SAFE MESSAGE EDIT
# =========================

async def safe_edit(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
):
    try:
        await callback.message.edit_text(
            text=text,
            reply_markup=reply_markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )

    except TelegramBadRequest as error:
        if "message is not modified" in str(error).lower():
            return

        await callback.message.answer(
            text=text,
            reply_markup=reply_markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )


# =========================
# АВТОЗАВЕРШЕНИЕ ЗАДАНИЙ
# =========================

async def update_finished_tasks(
    bot: Bot,
    user_id: int,
    task_type: str,
):
    """
    Если выполнено максимальное количество мест,
    переводит задание в finished и уведомляет владельца.

    Уведомление отправляется только во время перехода
    из active/paused в finished.
    """

    model = task_model(task_type)

    async with async_session() as session:
        result = await session.execute(
            select(model).where(
                model.owner_id == user_id,
                model.status.in_([
                    STATUS_ACTIVE,
                    STATUS_PAUSED,
                ])
            )
        )

        tasks = result.scalars().all()

        finished_tasks = []

        for task in tasks:
            if not is_task_completed(task):
                continue

            task.status = STATUS_FINISHED

            finished_tasks.append({
                "id": task.id,
                "title": get_task_title(task),
                "completed": int(
                    getattr(
                        task,
                        "completed_users",
                        0
                    ) or 0
                ),
                "max_users": int(
                    getattr(
                        task,
                        "max_users",
                        0
                    ) or 0
                ),
            })

        if finished_tasks:
            await session.commit()

    for task_data in finished_tasks:
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=" Мои задания",
                        icon_custom_emoji_id="5138736582194366367",
                        callback_data="my_tasks"
                    )
                ]
            ]
        )

        text = (
            f"{emoji.s32} <b>Задание выполнено полностью</b>\n\n"
            f"<b>{task_data['title']}</b>\n"
            f"ID: <code>{task_data['id']}</code>\n"
            f"Тип: <b>{task_type_name(task_type)}</b>\n\n"
            f"Выполнено: "
            f"<b>{task_data['completed']}/"
            f"{task_data['max_users']}</b>\n\n"
            f"Все доступные места задания были выполнены."
        )

        try:
            await bot.send_message(
                chat_id=user_id,
                text=text,
                reply_markup=keyboard,
                parse_mode="HTML"
            )
        except Exception:
            pass


# =========================
# COUNTS
# =========================

async def get_status_counts(
    user_id: int,
    task_type: str,
) -> dict[str, int]:
    model = task_model(task_type)

    async with async_session() as session:
        result = await session.execute(
            select(
                model.status,
                func.count(model.id)
            )
            .where(
                model.owner_id == user_id
            )
            .group_by(model.status)
        )

        rows = result.all()

    counts = {
        STATUS_ACTIVE: 0,
        STATUS_PAUSED: 0,
        STATUS_FINISHED: 0,
        STATUS_EXPIRED: 0,
        STATUS_DELETED: 0,
    }

    for status, count in rows:
        if status in counts:
            counts[status] = int(count or 0)

    return counts


async def get_total_count(
    user_id: int,
    task_type: str,
) -> int:
    model = task_model(task_type)

    async with async_session() as session:
        result = await session.execute(
            select(func.count(model.id)).where(
                model.owner_id == user_id
            )
        )

        return int(result.scalar() or 0)


# =========================
# ГЛАВНОЕ МЕНЮ МОИХ ЗАДАНИЙ
# =========================

def my_tasks_main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=" Задания за Stars",
                    style="success",
                    icon_custom_emoji_id="5008457489528652800",
                    callback_data="manage_tasks_type:stars"
                )
            ],
            [
                InlineKeyboardButton(
                    text=" Задания за Coins",
                    style="success",
                    icon_custom_emoji_id="5138630908819015371",
                    callback_data="manage_tasks_type:coins"
                )
            ],
            [
                InlineKeyboardButton(
                    text=" Создать задание",
                    icon_custom_emoji_id="5318863168376709909",
                    callback_data="advertise"
                )
            ],
            [
                InlineKeyboardButton(
                    text=" Назад",
                    style="primary",
                    icon_custom_emoji_id="5141271519137105905",
                    callback_data="cabinet"
                )
            ]
        ]
    )


@router.callback_query(F.data == "my_tasks")
async def open_my_tasks(
    callback: CallbackQuery,
):
    text = (
        "<b>Мои задания</b>\n\n"
        "Выберите тип заданий, которыми хотите управлять.\n\n"
        "Здесь можно посмотреть статистику, поставить "
        "задание на паузу, снова запустить его или удалить."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=my_tasks_main_keyboard()
    )

    await callback.answer()


# =========================
# МЕНЮ ТИПА ЗАДАНИЙ
# =========================

def task_sections_keyboard(
    task_type: str,
    counts: dict[str, int],
) -> InlineKeyboardMarkup:
    keyboard = []

    if counts[STATUS_ACTIVE] > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"🟢 Активные "
                    f"({counts[STATUS_ACTIVE]})"
                ),
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:active:0"
                )
            )
        ])

    if counts[STATUS_PAUSED] > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"⏸ На паузе "
                    f"({counts[STATUS_PAUSED]})"
                ),
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:paused:0"
                )
            )
        ])

    if counts[STATUS_FINISHED] > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"✅ Завершённые "
                    f"({counts[STATUS_FINISHED]})"
                ),
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:finished:0"
                )
            )
        ])

    if counts[STATUS_EXPIRED] > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"⌛ Истёкшие "
                    f"({counts[STATUS_EXPIRED]})"
                ),
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:expired:0"
                )
            )
        ])

    if counts[STATUS_DELETED] > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"🗑 Удалённые "
                    f"({counts[STATUS_DELETED]})"
                ),
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:deleted:0"
                )
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="➕ Создать задание",
            callback_data="advertise"
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text=" Назад",
            icon_custom_emoji_id="5141271519137105905",
            style="primary",
            callback_data="my_tasks"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


async def render_task_type_menu(
    callback: CallbackQuery,
    task_type: str,
):
    if task_type not in {
        TYPE_STARS,
        TYPE_COINS,
    }:
        return await callback.answer(
            "Неизвестный тип заданий.",
            show_alert=True
        )

    await update_finished_tasks(
        bot=callback.bot,
        user_id=callback.from_user.id,
        task_type=task_type,
    )

    counts = await get_status_counts(
        user_id=callback.from_user.id,
        task_type=task_type,
    )

    total = sum(counts.values())

    text = (
        f"<b>Мои задания за "
        f"{task_type_name(task_type)}</b>\n\n"
        f"Всего создано: <b>{total}</b>\n\n"
        f"Активные: <b>{counts[STATUS_ACTIVE]}</b>\n"
        f"На паузе: <b>{counts[STATUS_PAUSED]}</b>\n"
        f"Завершённые: "
        f"<b>{counts[STATUS_FINISHED]}</b>\n"
        f"Истёкшие: <b>{counts[STATUS_EXPIRED]}</b>\n"
        f"Удалённые: <b>{counts[STATUS_DELETED]}</b>"
    )

    if total == 0:
        text += (
            "\n\nУ вас пока нет заданий этого типа."
        )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=task_sections_keyboard(
            task_type=task_type,
            counts=counts,
        )
    )


@router.callback_query(
    F.data.startswith("manage_tasks_type:")
)
async def open_task_type_menu(
    callback: CallbackQuery,
):
    task_type = callback.data.split(":")[1]

    await render_task_type_menu(
        callback=callback,
        task_type=task_type,
    )

    await callback.answer()


# =========================
# ПОЛУЧЕНИЕ ЗАДАНИЙ
# =========================

async def get_tasks_by_status(
    user_id: int,
    task_type: str,
    status: str,
):
    model = task_model(task_type)

    async with async_session() as session:
        result = await session.execute(
            select(model)
            .where(
                model.owner_id == user_id,
                model.status == status,
            )
            .order_by(model.id.desc())
        )

        return result.scalars().all()


# =========================
# ТЕКСТ ЗАДАНИЯ
# =========================

def build_task_text(
    task,
    task_type: str,
    status: str,
    page: int,
    total: int,
) -> str:
    title = get_task_title(task)

    reward = to_decimal(
        getattr(task, "reward", 0)
    )

    max_users = int(
        getattr(task, "max_users", 0) or 0
    )

    completed_users = int(
        getattr(task, "completed_users", 0) or 0
    )

    remaining_users = max(
        max_users - completed_users,
        0
    )

    total_budget = calculate_total_budget(task)
    spent_budget = calculate_spent_budget(task)
    remaining_budget = calculate_remaining_budget(task)
    refund = calculate_refund(task)

    symbol = currency_symbol(task_type)

    task_kind = getattr(
        task,
        "task_type",
        None
    )

    if task_kind == "channel":
        task_kind_name = "Канал"
    elif task_kind == "chat":
        task_kind_name = "Чат"
    else:
        task_kind_name = "Не указано"

    text = (
        f"<b>{status_icon(status)} "
        f"{status_name(status)}</b>\n\n"
        f"<b>{title}</b>\n"
        f"ID задания: <code>{task.id}</code>\n"
        f"Тип рекламы: <b>{task_kind_name}</b>\n"
        f"Оплата: <b>{task_type_name(task_type)}</b>\n\n"
        f"<b>Статистика</b>\n"
        f"Выполнено: "
        f"<b>{completed_users}/{max_users}</b>\n"
        f"Осталось мест: "
        f"<b>{remaining_users}</b>\n"
        f"Процент выполнения: "
        f"<b>{calculate_percent(completed_users, max_users)}%</b>\n\n"
        f"<b>Бюджет</b>\n"
        f"Награда за выполнение: "
        f"<b>{money(reward)} {symbol}</b>\n"
        f"Общий бюджет: "
        f"<b>{money(total_budget)} {symbol}</b>\n"
        f"Потрачено: "
        f"<b>{money(spent_budget)} {symbol}</b>\n"
        f"Остаток: "
        f"<b>{money(remaining_budget)} {symbol}</b>\n\n"
        f"При удалении вернётся: "
        f"<b>{money(refund)} {symbol}</b>\n"
        f"Возврат составляет "
        f"<b>85% оставшегося бюджета</b>.\n\n"
        f"Задание: <b>{page + 1}/{total}</b>"
    )

    return text


def calculate_percent(
    completed: int,
    maximum: int,
) -> int:
    if maximum <= 0:
        return 0

    result = int(
        completed / maximum * 100
    )

    return min(max(result, 0), 100)


# =========================
# КЛАВИАТУРА ЗАДАНИЯ
# =========================

def task_control_keyboard(
    task,
    task_type: str,
    status: str,
    page: int,
    total: int,
) -> InlineKeyboardMarkup:
    keyboard = []

    action_row = []

    if status == STATUS_ACTIVE:
        action_row.append(
            InlineKeyboardButton(
                text="⏸ Поставить на паузу",
                callback_data=(
                    f"manage_task_pause:"
                    f"{task_type}:{task.id}:"
                    f"{status}:{page}"
                )
            )
        )

    elif status == STATUS_PAUSED:
        action_row.append(
            InlineKeyboardButton(
                text="▶️ Запустить",
                callback_data=(
                    f"manage_task_resume:"
                    f"{task_type}:{task.id}:"
                    f"{status}:{page}"
                )
            )
        )

    if status not in {
        STATUS_DELETED,
        STATUS_FINISHED,
    }:
        action_row.append(
            InlineKeyboardButton(
                text="🗑 Удалить",
                callback_data=(
                    f"manage_task_delete_confirm:"
                    f"{task_type}:{task.id}:"
                    f"{status}:{page}"
                )
            )
        )

    if action_row:
        keyboard.append(action_row)

    link = get_task_link(task)

    if link and status != STATUS_DELETED:
        keyboard.append([
            InlineKeyboardButton(
                text="🔗 Открыть задание",
                url=link
            )
        ])

    if total > 1:
        previous_page = (
            page - 1
            if page > 0
            else total - 1
        )

        next_page = (
            page + 1
            if page < total - 1
            else 0
        )

        keyboard.append([
            InlineKeyboardButton(
                text="⬅️",
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:{status}:"
                    f"{previous_page}"
                )
            ),
            InlineKeyboardButton(
                text=f"{page + 1}/{total}",
                callback_data="manage_tasks_none"
            ),
            InlineKeyboardButton(
                text="➡️",
                callback_data=(
                    f"manage_tasks_list:"
                    f"{task_type}:{status}:"
                    f"{next_page}"
                )
            ),
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="⬅️ К разделам",
            callback_data=(
                f"manage_tasks_type:{task_type}"
            )
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text=" Мои задания",
            icon_custom_emoji_id="5138736582194366367",
            style="primary",
            callback_data="my_tasks"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


# =========================
# ОТОБРАЖЕНИЕ СПИСКА
# =========================

async def render_task_list(
    callback: CallbackQuery,
    task_type: str,
    status: str,
    page: int,
):
    if task_type not in {
        TYPE_STARS,
        TYPE_COINS,
    }:
        return await callback.answer(
            "Неизвестный тип заданий.",
            show_alert=True
        )

    if status not in ALLOWED_STATUSES:
        return await callback.answer(
            "Неизвестный раздел.",
            show_alert=True
        )

    await update_finished_tasks(
        bot=callback.bot,
        user_id=callback.from_user.id,
        task_type=task_type,
    )

    tasks = await get_tasks_by_status(
        user_id=callback.from_user.id,
        task_type=task_type,
        status=status,
    )

    if not tasks:
        text = (
            f"<b>{status_icon(status)} "
            f"{status_name(status)}</b>\n\n"
            f"В этом разделе пока нет заданий."
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⬅️ К разделам",
                        style="primary",
                        icon_custom_emoji_id="5141271519137105905",
                        callback_data=(
                            f"manage_tasks_type:"
                            f"{task_type}"
                        )
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=" Создать задание",
                        icon_custom_emoji_id="5318863168376709909",
                        callback_data="advertise"
                    )
                ]
            ]
        )

        await safe_edit(
            callback=callback,
            text=text,
            reply_markup=keyboard,
        )

        return

    total = len(tasks)

    if page < 0:
        page = total - 1

    if page >= total:
        page = 0

    task = tasks[page]

    await safe_edit(
        callback=callback,
        text=build_task_text(
            task=task,
            task_type=task_type,
            status=status,
            page=page,
            total=total,
        ),
        reply_markup=task_control_keyboard(
            task=task,
            task_type=task_type,
            status=status,
            page=page,
            total=total,
        )
    )


@router.callback_query(
    F.data.startswith("manage_tasks_list:")
)
async def open_task_list(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 4:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True
        )

    task_type = parts[1]
    status = parts[2]

    try:
        page = int(parts[3])
    except ValueError:
        page = 0

    await render_task_list(
        callback=callback,
        task_type=task_type,
        status=status,
        page=page,
    )

    await callback.answer()


# =========================
# ПУСТАЯ КНОПКА
# =========================

@router.callback_query(
    F.data == "manage_tasks_none"
)
async def empty_button(
    callback: CallbackQuery,
):
    await callback.answer()


# =========================
# ПОИСК КОНКРЕТНОГО ЗАДАНИЯ
# =========================

async def get_owned_task(
    session,
    task_type: str,
    task_id: int,
    owner_id: int,
):
    model = task_model(task_type)

    result = await session.execute(
        select(model).where(
            model.id == task_id,
            model.owner_id == owner_id,
        )
    )

    return result.scalar_one_or_none()


# =========================
# ПАУЗА
# =========================

@router.callback_query(
    F.data.startswith("manage_task_pause:")
)
async def pause_task(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 5:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True
        )

    task_type = parts[1]
    task_id = int(parts[2])
    list_status = parts[3]
    page = int(parts[4])

    async with async_session() as session:
        task = await get_owned_task(
            session=session,
            task_type=task_type,
            task_id=task_id,
            owner_id=callback.from_user.id,
        )

        if task is None:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.status != STATUS_ACTIVE:
            return await callback.answer(
                "Поставить на паузу можно "
                "только активное задание.",
                show_alert=True
            )

        if is_task_completed(task):
            task.status = STATUS_FINISHED
            await session.commit()

            return await callback.answer(
                "Задание уже завершено.",
                show_alert=True
            )

        task.status = STATUS_PAUSED

        await session.commit()

    await render_task_list(
        callback=callback,
        task_type=task_type,
        status=list_status,
        page=page,
    )

    await callback.answer(
        "Задание поставлено на паузу."
    )


# =========================
# ЗАПУСК
# =========================

@router.callback_query(
    F.data.startswith("manage_task_resume:")
)
async def resume_task(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 5:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True
        )

    task_type = parts[1]
    task_id = int(parts[2])
    list_status = parts[3]
    page = int(parts[4])

    async with async_session() as session:
        task = await get_owned_task(
            session=session,
            task_type=task_type,
            task_id=task_id,
            owner_id=callback.from_user.id,
        )

        if task is None:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.status != STATUS_PAUSED:
            return await callback.answer(
                "Запустить можно только "
                "задание на паузе.",
                show_alert=True
            )

        if is_task_completed(task):
            task.status = STATUS_FINISHED
            await session.commit()

            return await callback.answer(
                "Задание уже завершено.",
                show_alert=True
            )

        task.status = STATUS_ACTIVE

        await session.commit()

    await render_task_list(
        callback=callback,
        task_type=task_type,
        status=list_status,
        page=page,
    )

    await callback.answer(
        "Задание снова активно."
    )


# =========================
# ПОДТВЕРЖДЕНИЕ УДАЛЕНИЯ
# =========================

@router.callback_query(
    F.data.startswith(
        "manage_task_delete_confirm:"
    )
)
async def delete_task_confirm(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 5:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True
        )

    task_type = parts[1]
    task_id = int(parts[2])
    list_status = parts[3]
    page = int(parts[4])

    async with async_session() as session:
        task = await get_owned_task(
            session=session,
            task_type=task_type,
            task_id=task_id,
            owner_id=callback.from_user.id,
        )

        if task is None:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.status == STATUS_DELETED:
            return await callback.answer(
                "Задание уже удалено.",
                show_alert=True
            )

        if task.status == STATUS_FINISHED:
            return await callback.answer(
                "Завершённое задание удалить нельзя.",
                show_alert=True
            )

        refund = calculate_refund(task)
        symbol = currency_symbol(task_type)

        text = (
            "<b>Удаление задания</b>\n\n"
            f"<b>{get_task_title(task)}</b>\n"
            f"ID: <code>{task.id}</code>\n\n"
            f"Оставшийся бюджет: "
            f"<b>{money(calculate_remaining_budget(task))} "
            f"{symbol}</b>\n"
            f"Возврат на баланс: "
            f"<b>{money(refund)} {symbol}</b>\n\n"
            f"При удалении возвращается "
            f"<b>85% оставшегося бюджета</b>.\n"
            f"После удаления задание нельзя восстановить."
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Удалить",
                        callback_data=(
                            f"manage_task_delete:"
                            f"{task_type}:{task_id}:"
                            f"{list_status}:{page}"
                        )
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="❌ Отмена",
                        callback_data=(
                            f"manage_tasks_list:"
                            f"{task_type}:{list_status}:"
                            f"{page}"
                        )
                    )
                ]
            ]
        )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=keyboard,
    )

    await callback.answer()


# =========================
# УДАЛЕНИЕ
# =========================

@router.callback_query(
    F.data.startswith("manage_task_delete:")
)
async def delete_task(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 5:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True
        )

    task_type = parts[1]
    task_id = int(parts[2])
    old_status = parts[3]
    page = int(parts[4])

    async with async_session() as session:
        task = await get_owned_task(
            session=session,
            task_type=task_type,
            task_id=task_id,
            owner_id=callback.from_user.id,
        )

        if task is None:
            return await callback.answer(
                "Задание не найдено.",
                show_alert=True
            )

        if task.status == STATUS_DELETED:
            return await callback.answer(
                "Задание уже удалено.",
                show_alert=True
            )

        if task.status == STATUS_FINISHED:
            return await callback.answer(
                "Завершённое задание удалить нельзя.",
                show_alert=True
            )

        user_result = await session.execute(
            select(User).where(
                User.telegram_id
                == callback.from_user.id
            )
        )

        user = user_result.scalar_one_or_none()

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        refund = calculate_refund(task)

        if task_type == TYPE_COINS:
            current_balance = to_decimal(
                getattr(user, "coin_balance", 0)
            )

            user.coin_balance = (
                current_balance + refund
            )

        else:
            current_balance = to_decimal(
                getattr(user, "ad_balance", 0)
            )

            user.ad_balance = (
                current_balance + refund
            )

        task.status = STATUS_DELETED

        # Если такие поля есть в модели —
        # сохраняем информацию о возврате.
        if hasattr(task, "refund_amount"):
            task.refund_amount = refund

        if hasattr(task, "refunded"):
            task.refunded = True

        await session.commit()

    symbol = currency_symbol(task_type)

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Удалённые задания",
                    callback_data=(
                        f"manage_tasks_list:"
                        f"{task_type}:deleted:0"
                    )
                )
            ],
            [
                InlineKeyboardButton(
                    text="📋 К разделам",
                    callback_data=(
                        f"manage_tasks_type:{task_type}"
                    )
                )
            ],
            [
                InlineKeyboardButton(
                    text="➕ Создать задание",
                    callback_data="advertise"
                )
            ]
        ]
    )

    text = (
        "<b>Задание удалено</b>\n\n"
        f"На ваш баланс возвращено:\n"
        f"<b>{money(refund)} {symbol}</b>\n\n"
        f"Возврат составил "
        f"<b>85% оставшегося бюджета</b>."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=keyboard,
    )

    await callback.answer(
        f"Возвращено {money(refund)} {symbol}",
        show_alert=True
    )