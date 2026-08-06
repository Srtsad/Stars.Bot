from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import (
    CoinTask,
    CoinTaskCompletion,
    Task,
    TaskCompletion,
    User,
)

from app.services.referral_service import (
    activate_referral,
)


router = Router()


# =========================
# НАСТРОЙКИ
# =========================

TASKS_PER_PAGE = 10

# Только Stars замораживаются на 7 дней
HOLD_DAYS = 7

TYPE_STARS = "stars"
TYPE_COINS = "coins"

TARGET_CHANNEL = "channel"
TARGET_GROUP = "group"

STATUS_ACTIVE = "active"
STATUS_PAUSED = "paused"
STATUS_FINISHED = "finished"
STATUS_DELETED = "deleted"
STATUS_EXPIRED = "expired"

COMPLETION_FROZEN = "frozen"
COMPLETION_APPROVED = "approved"
COMPLETION_CANCELLED = "cancelled"
COMPLETION_WARNING = "warning"

DEFAULT_STAR_REWARD = Decimal("0.25")


# =========================
# ВРЕМЯ
# =========================

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def make_aware(
    value: datetime | None,
) -> datetime | None:
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(
            tzinfo=timezone.utc
        )

    return value


# =========================
# ЧИСЛА
# =========================

def to_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0.00")

    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0.00")


def fmt_decimal(value) -> str:
    number = to_decimal(value).quantize(
        Decimal("0.01"),
        rounding=ROUND_DOWN,
    )

    text = format(number, "f")

    if "." in text:
        text = text.rstrip("0").rstrip(".")

    return text or "0"


def fmt_int(value) -> str:
    try:
        number = int(
            to_decimal(value)
        )
    except Exception:
        number = 0

    return f"{number:,}".replace(",", ".")


def reward_text(
    task_type: str,
    reward,
) -> str:
    if task_type == TYPE_COINS:
        return (
            f"+{fmt_int(reward)} Coins"
        )

    return (
        f"+{fmt_decimal(reward)} ⭐"
    )


# =========================
# МОДЕЛИ
# =========================

def get_task_model(
    task_type: str,
):
    if task_type == TYPE_COINS:
        return CoinTask

    return Task


def get_completion_model(
    task_type: str,
):
    if task_type == TYPE_COINS:
        return CoinTaskCompletion

    return TaskCompletion


def get_task_title(task) -> str:
    title = (
        getattr(
            task,
            "channel_title",
            None,
        )
        or getattr(
            task,
            "title",
            None,
        )
        or getattr(
            task,
            "channel_username",
            None,
        )
        or f"Задание #{task.id}"
    )

    return escape(str(title))


def get_task_link(
    task,
) -> str | None:
    invite_link = getattr(
        task,
        "invite_link",
        None,
    )

    if invite_link:
        return str(invite_link)

    username = getattr(
        task,
        "channel_username",
        None,
    )

    if username:
        username = (
            str(username)
            .strip()
            .lstrip("@")
        )

        if username:
            return (
                f"https://t.me/{username}"
            )

    return None


def get_task_reward(
    task,
    task_type: str,
) -> Decimal:
    reward = to_decimal(
        getattr(
            task,
            "reward",
            0,
        )
    )

    if (
        task_type == TYPE_STARS
        and reward <= 0
    ):
        return DEFAULT_STAR_REWARD

    return reward


def get_completed_users(
    task,
) -> int:
    return int(
        getattr(
            task,
            "completed_users",
            0,
        )
        or 0
    )


def get_max_users(
    task,
) -> int:
    return int(
        getattr(
            task,
            "max_users",
            0,
        )
        or 0
    )


def task_has_places(
    task,
) -> bool:
    max_users = get_max_users(task)
    completed_users = (
        get_completed_users(task)
    )

    if max_users <= 0:
        return False

    return completed_users < max_users


def normalize_target_type(
    task,
) -> str:
    value = str(
        getattr(
            task,
            "task_type",
            "",
        )
        or ""
    ).lower()

    if value in {
        "group",
        "chat",
        "supergroup",
        "группа",
        "чат",
    }:
        return TARGET_GROUP

    return TARGET_CHANNEL


def is_task_available(
    task,
) -> bool:
    if (
        getattr(
            task,
            "status",
            None,
        )
        != STATUS_ACTIVE
    ):
        return False

    if not task_has_places(task):
        return False

    expires_at = make_aware(
        getattr(
            task,
            "expires_at",
            None,
        )
    )

    if (
        expires_at is not None
        and expires_at <= now_utc()
    ):
        return False

    return True


# =========================
# ПРОВЕРКА УЧАСТНИКА
# =========================

async def is_user_member(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id,
        )

    except (
        TelegramBadRequest,
        TelegramForbiddenError,
    ):
        return False

    status = str(
        member.status
    ).lower()

    if status in {
        "member",
        "administrator",
        "creator",
        "owner",
    }:
        return True

    if status == "restricted":
        return bool(
            getattr(
                member,
                "is_member",
                False,
            )
        )

    return False


# =========================
# БЕЗОПАСНОЕ ИЗМЕНЕНИЕ
# =========================

async def safe_edit(
    callback: CallbackQuery,
    text: str,
    reply_markup: (
        InlineKeyboardMarkup | None
    ) = None,
):
    try:
        await callback.message.edit_text(
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )

    except TelegramBadRequest as error:
        error_text = str(error).lower()

        if (
            "message is not modified"
            in error_text
        ):
            return

        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


# =========================
# ГЛАВНОЕ МЕНЮ ЗАДАНИЙ
# =========================

def earn_type_keyboard(
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=(
                        "🪙 Заработать Coins"
                    ),
                    callback_data=(
                        "earn_type:coins"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text=(
                        "⭐ Заработать Stars"
                    ),
                    callback_data=(
                        "earn_type:stars"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="cabinet",
                )
            ],
        ]
    )


async def show_earn_type_menu(
    message_or_callback,
    edit: bool = False,
):
    text = (
        "<b>Задания</b>\n\n"
        "Выберите тип заданий, "
        "которые хотите выполнять."
    )

    if edit:
        await safe_edit(
            callback=message_or_callback,
            text=text,
            reply_markup=(
                earn_type_keyboard()
            ),
        )
        return

    await message_or_callback.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=(
            earn_type_keyboard()
        ),
    )


@router.message(
    F.text.in_({
        "Задания",
        "Заработать звёзды",
        "Заработать Stars",
        "Заработать коины",
        "Заработать Coins",
    })
)
async def show_tasks_menu(
    message: Message,
):
    await show_earn_type_menu(
        message_or_callback=message,
        edit=False,
    )


@router.callback_query(
    F.data == "earn_tasks"
)
async def show_tasks_menu_callback(
    callback: CallbackQuery,
):
    await show_earn_type_menu(
        message_or_callback=callback,
        edit=True,
    )

    await callback.answer()


# =========================
# ДОСТУПНЫЕ ЗАДАНИЯ
# =========================

async def get_available_tasks(
    user_id: int,
    task_type: str,
    target_type: str | None = None,
):
    task_model = get_task_model(
        task_type
    )

    completion_model = (
        get_completion_model(
            task_type
        )
    )

    async with async_session() as session:
        completed_result = (
            await session.execute(
                select(
                    completion_model.task_id
                ).where(
                    completion_model.user_id
                    == user_id,

                    completion_model.status
                    != COMPLETION_CANCELLED,
                )
            )
        )

        completed_task_ids = {
            int(task_id)
            for task_id
            in completed_result
            .scalars()
            .all()
        }

        result = await session.execute(
            select(task_model)
            .where(
                task_model.owner_id
                != user_id,

                task_model.status
                == STATUS_ACTIVE,
            )
            .order_by(
                task_model.reward.desc(),
                task_model.id.desc(),
            )
        )

        tasks = result.scalars().all()

    available_tasks = []

    for task in tasks:
        if task.id in completed_task_ids:
            continue

        if not is_task_available(task):
            continue

        if (
            target_type is not None
            and normalize_target_type(task)
            != target_type
        ):
            continue

        if not get_task_link(task):
            continue

        available_tasks.append(task)

    return available_tasks


async def get_task_counts(
    user_id: int,
    task_type: str,
) -> tuple[int, int]:
    tasks = await get_available_tasks(
        user_id=user_id,
        task_type=task_type,
        target_type=None,
    )

    channel_count = 0
    group_count = 0

    for task in tasks:
        if (
            normalize_target_type(task)
            == TARGET_GROUP
        ):
            group_count += 1
        else:
            channel_count += 1

    return channel_count, group_count


# =========================
# ВЫБОР ТИПА ЗАДАНИЙ
# =========================

def target_type_keyboard(
    task_type: str,
    channel_count: int,
    group_count: int,
) -> InlineKeyboardMarkup:
    keyboard = []

    if channel_count > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    "📢 Подписаться "
                    f"на канал ({channel_count})"
                ),
                callback_data=(
                    f"earn_list:{task_type}:"
                    "channel:0"
                ),
            )
        ])

    if group_count > 0:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    "👥 Вступить "
                    f"в группу ({group_count})"
                ),
                callback_data=(
                    f"earn_list:{task_type}:"
                    "group:0"
                ),
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=(
                f"earn_type:{task_type}"
            ),
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="earn_tasks",
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


@router.callback_query(
    F.data.startswith("earn_type:")
)
async def select_earn_type(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 2:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True,
        )

    task_type = parts[1]

    if task_type not in {
        TYPE_STARS,
        TYPE_COINS,
    }:
        return await callback.answer(
            "Неизвестный тип заданий.",
            show_alert=True,
        )

    channel_count, group_count = (
        await get_task_counts(
            user_id=callback.from_user.id,
            task_type=task_type,
        )
    )

    currency_name = (
        "Coins"
        if task_type == TYPE_COINS
        else "Stars"
    )

    text = (
        f"<b>Заработать "
        f"{currency_name}</b>\n\n"

        "Задания на каналы: "
        f"<b>{channel_count}</b>\n"

        "Задания на группы: "
        f"<b>{group_count}</b>\n\n"

        "Выберите способ заработка ниже."
    )

    if (
        channel_count == 0
        and group_count == 0
    ):
        text += (
            "\n\nСейчас доступных заданий нет. "
            "Нажмите «Обновить» немного позже."
        )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=target_type_keyboard(
            task_type=task_type,
            channel_count=channel_count,
            group_count=group_count,
        ),
    )

    await callback.answer()


# =========================
# КЛАВИАТУРА ЗАДАНИЙ
# =========================

def tasks_list_keyboard(
    tasks: list,
    task_type: str,
    target_type: str,
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    keyboard = []

    for task in tasks:
        reward = get_task_reward(
            task=task,
            task_type=task_type,
        )

        link = get_task_link(task)

        if not link:
            continue

        keyboard.append([
            InlineKeyboardButton(
                text=reward_text(
                    task_type=task_type,
                    reward=reward,
                ),
                callback_data="earn_none",
            ),
            InlineKeyboardButton(
                text=(
                    "📢 Подписаться"
                    if (
                        target_type
                        == TARGET_CHANNEL
                    )
                    else "👥 Вступить"
                ),
                url=link,
            ),
        ])

        keyboard.append([
            InlineKeyboardButton(
                text=(
                    "✅ Проверить выполнение"
                ),
                callback_data=(
                    f"earn_check:{task_type}:"
                    f"{target_type}:"
                    f"{task.id}:{page}"
                ),
            )
        ])

    if total_pages > 1:
        previous_page = (
            page - 1
            if page > 0
            else total_pages - 1
        )

        next_page = (
            page + 1
            if page < total_pages - 1
            else 0
        )

        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"◀️ {previous_page + 1}"
                ),
                callback_data=(
                    f"earn_list:{task_type}:"
                    f"{target_type}:"
                    f"{previous_page}"
                ),
            ),
            InlineKeyboardButton(
                text=(
                    f"{page + 1}/{total_pages}"
                ),
                callback_data="earn_none",
            ),
            InlineKeyboardButton(
                text=(
                    f"{next_page + 1} ▶️"
                ),
                callback_data=(
                    f"earn_list:{task_type}:"
                    f"{target_type}:"
                    f"{next_page}"
                ),
            ),
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="🔄 Обновить задания",
            callback_data=(
                f"earn_list:{task_type}:"
                f"{target_type}:{page}"
            ),
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data=(
                f"earn_type:{task_type}"
            ),
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


# =========================
# ОТОБРАЖЕНИЕ ЗАДАНИЙ
# =========================

async def render_tasks_list(
    callback: CallbackQuery,
    task_type: str,
    target_type: str,
    page: int,
):
    if task_type not in {
        TYPE_STARS,
        TYPE_COINS,
    }:
        return await callback.answer(
            "Неизвестный тип заданий.",
            show_alert=True,
        )

    if target_type not in {
        TARGET_CHANNEL,
        TARGET_GROUP,
    }:
        return await callback.answer(
            "Неизвестный тип задания.",
            show_alert=True,
        )

    tasks = await get_available_tasks(
        user_id=callback.from_user.id,
        task_type=task_type,
        target_type=target_type,
    )

    total_tasks = len(tasks)

    if total_tasks == 0:
        target_name = (
            "каналы"
            if target_type
            == TARGET_CHANNEL
            else "группы"
        )

        text = (
            "<b>Доступные задания</b>\n\n"
            "Сейчас нет доступных заданий "
            f"на {target_name}.\n\n"
            "Попробуйте обновить список позже."
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="🔄 Обновить",
                        callback_data=(
                            f"earn_list:"
                            f"{task_type}:"
                            f"{target_type}:0"
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="⬅️ Назад",
                        callback_data=(
                            f"earn_type:"
                            f"{task_type}"
                        ),
                    )
                ],
            ]
        )

        await safe_edit(
            callback=callback,
            text=text,
            reply_markup=keyboard,
        )

        return

    total_pages = (
        total_tasks
        + TASKS_PER_PAGE
        - 1
    ) // TASKS_PER_PAGE

    if page < 0:
        page = total_pages - 1

    if page >= total_pages:
        page = 0

    start = page * TASKS_PER_PAGE
    end = start + TASKS_PER_PAGE

    page_tasks = tasks[start:end]

    currency_name = (
        "Coins"
        if task_type == TYPE_COINS
        else "Stars"
    )

    target_name = (
        "каналы"
        if target_type == TARGET_CHANNEL
        else "группы"
    )

    if task_type == TYPE_COINS:
        rules_text = (
            "<blockquote>"
            "После успешной проверки Coins сразу "
            "поступят на ваш Coins-баланс.\n\n"
            "Одно и то же задание можно выполнить "
            "только один раз."
            "</blockquote>"
        )
    else:
        rules_text = (
            "<blockquote>"
            "Запрещено отписываться от канала "
            "или выходить из группы раньше чем "
            "через 7 дней.\n\n"
            "В противном случае награда будет "
            "аннулирована, а возможность выполнять "
            "задания может быть временно заблокирована."
            "</blockquote>"
        )

    text = (
        f"<b>Задания за "
        f"{currency_name}</b>\n\n"

        f"Тип: <b>{target_name}</b>\n"

        "Доступно заданий: "
        f"<b>{total_tasks}</b>\n\n"

        "Нажмите на кнопки ниже, "
        "чтобы выбрать задание.\n\n"

        f"{rules_text}\n\n"

        "Сверху находятся самые "
        "прибыльные задания."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=tasks_list_keyboard(
            tasks=page_tasks,
            task_type=task_type,
            target_type=target_type,
            page=page,
            total_pages=total_pages,
        ),
    )


@router.callback_query(
    F.data.startswith("earn_list:")
)
async def show_tasks_list(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 4:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True,
        )

    task_type = parts[1]
    target_type = parts[2]

    try:
        page = int(parts[3])
    except ValueError:
        page = 0

    await render_tasks_list(
        callback=callback,
        task_type=task_type,
        target_type=target_type,
        page=page,
    )

    await callback.answer()


@router.callback_query(
    F.data == "earn_none"
)
async def empty_button(
    callback: CallbackQuery,
):
    await callback.answer()


# =========================
# ПРОВЕРКА ЗАДАНИЯ
# =========================

@router.callback_query(
    F.data.startswith("earn_check:")
)
async def check_earn_task(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 5:
        return await callback.answer(
            "Ошибка кнопки.",
            show_alert=True,
        )

    task_type = parts[1]
    target_type = parts[2]

    try:
        task_id = int(parts[3])
        page = int(parts[4])
    except ValueError:
        return await callback.answer(
            "Ошибка задания.",
            show_alert=True,
        )

    if task_type not in {
        TYPE_STARS,
        TYPE_COINS,
    }:
        return await callback.answer(
            "Неизвестный тип задания.",
            show_alert=True,
        )

    if target_type not in {
        TARGET_CHANNEL,
        TARGET_GROUP,
    }:
        return await callback.answer(
            "Неизвестный тип задания.",
            show_alert=True,
        )

    task_model = get_task_model(
        task_type
    )

    completion_model = (
        get_completion_model(
            task_type
        )
    )

    user_id = callback.from_user.id
    owner_notification = None
    reward = Decimal("0.00")

    async with async_session() as session:
        # Блокируем задание, чтобы два пользователя
        # не заняли последнее место одновременно
        task_result = await session.execute(
            select(task_model)
            .where(
                task_model.id == task_id
            )
            .with_for_update()
        )

        task = (
            task_result.scalar_one_or_none()
        )

        if task is None:
            await callback.answer(
                "Задание не найдено.",
                show_alert=True,
            )

            return await render_tasks_list(
                callback=callback,
                task_type=task_type,
                target_type=target_type,
                page=page,
            )

        if task.owner_id == user_id:
            return await callback.answer(
                "Свои задания выполнять нельзя.",
                show_alert=True,
            )

        if not is_task_available(task):
            await callback.answer(
                "Задание больше недоступно.",
                show_alert=True,
            )

            return await render_tasks_list(
                callback=callback,
                task_type=task_type,
                target_type=target_type,
                page=page,
            )

        if (
            normalize_target_type(task)
            != target_type
        ):
            return await callback.answer(
                "Тип задания изменился.",
                show_alert=True,
            )

        # Проверяем, выполнял ли пользователь
        # это задание раньше
        completion_result = (
            await session.execute(
                select(completion_model)
                .where(
                    completion_model.task_id
                    == task.id,

                    completion_model.user_id
                    == user_id,
                )
            )
        )

        old_completion = (
            completion_result
            .scalar_one_or_none()
        )

        if (
            old_completion is not None
            and old_completion.status
            != COMPLETION_CANCELLED
        ):
            return await callback.answer(
                "Вы уже выполняли это задание.",
                show_alert=True,
            )

        chat_id = getattr(
            task,
            "chat_id",
            None,
        )

        if chat_id is None:
            return await callback.answer(
                "У задания не указан "
                "канал или группа.",
                show_alert=True,
            )

        # Проверяем реальную подписку
        subscribed = await is_user_member(
            bot=callback.bot,
            chat_id=chat_id,
            user_id=user_id,
        )

        if not subscribed:
            message_text = (
                "Вы ещё не подписались "
                "на канал."
                if (
                    target_type
                    == TARGET_CHANNEL
                )
                else
                "Вы ещё не вступили "
                "в группу."
            )

            return await callback.answer(
                message_text,
                show_alert=True,
            )

        # Блокируем пользователя на время
        # изменения его баланса
        user_result = await session.execute(
            select(User)
            .where(
                User.telegram_id == user_id
            )
            .with_for_update()
        )

        user = (
            user_result.scalar_one_or_none()
        )

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True,
            )

        reward = get_task_reward(
            task=task,
            task_type=task_type,
        )

        if reward <= 0:
            return await callback.answer(
                "У задания некорректная награда.",
                show_alert=True,
            )

        # Если старая отменённая запись есть,
        # удаляем её перед созданием новой
        if old_completion is not None:
            await session.delete(
                old_completion
            )
            await session.flush()

        if task_type == TYPE_COINS:
            # =================================
            # COINS НАЧИСЛЯЮТСЯ СРАЗУ
            # =================================

            user.coin_balance = (
                to_decimal(
                    getattr(
                        user,
                        "coin_balance",
                        0,
                    )
                )
                + reward
            )

            # Запись нужна для истории и защиты
            # от повторного выполнения.
            #
            # monitoring_until ставим now_utc(),
            # потому что колонка в PostgreSQL
            # имеет ограничение NOT NULL.
            completion = CoinTaskCompletion(
                task_id=task.id,
                user_id=user_id,
                reward=reward,
                status=COMPLETION_APPROVED,
                monitoring_until=now_utc(),
                last_check=now_utc(),
                warning_sent=False,
                warning_until=None,
                reward_removed=False,
            )

        else:
            # =================================
            # STARS ЗАМОРАЖИВАЮТСЯ НА 7 ДНЕЙ
            # =================================

            hold_until = (
                now_utc()
                + timedelta(
                    days=HOLD_DAYS
                )
            )

            completion = TaskCompletion(
                task_id=task.id,
                user_id=user_id,
                reward=reward,
                status=COMPLETION_FROZEN,
                freeze_until=hold_until,
                last_check=now_utc(),
                warning_sent=False,
                warning_until=None,
            )

            user.pending_withdraw = (
                to_decimal(
                    getattr(
                        user,
                        "pending_withdraw",
                        0,
                    )
                )
                + reward
            )

        # Увеличиваем число выполнений
        task.completed_users = (
            get_completed_users(task)
            + 1
        )

        # Учитываем потраченный бюджет
        if hasattr(
            task,
            "spent_budget",
        ):
            task.spent_budget = (
                to_decimal(
                    getattr(
                        task,
                        "spent_budget",
                        0,
                    )
                )
                + reward
            )

        session.add(completion)

        # Если все места заняты,
        # завершаем задание
        if (
            get_completed_users(task)
            >= get_max_users(task)
        ):
            task.status = STATUS_FINISHED

            owner_notification = {
                "owner_id": task.owner_id,
                "task_id": task.id,
                "title": get_task_title(task),
                "completed": (
                    get_completed_users(task)
                ),
                "maximum": (
                    get_max_users(task)
                ),
                "task_type": task_type,
            }

        await session.commit()

    # =========================================
    # РЕФЕРАЛЬНАЯ НАГРАДА
    # =========================================
    # После первого успешно выполненного
    # Stars- или Coins-задания реферал
    # становится активным.
    #
    # Функция сама защищена от повторной
    # выплаты и повторного увеличения счётчика.
    await activate_referral(
        bot=callback.bot,
        referred_user_id=user_id,
        source_type=(
            "coin_task_completion"
            if task_type == TYPE_COINS
            else "stars_task_completion"
        ),
    )

    # Уведомляем владельца,
    # если задание завершено
    if owner_notification:
        await notify_owner_task_finished(
            bot=callback.bot,
            data=owner_notification,
        )

    if task_type == TYPE_COINS:
        alert_text = (
            "Задание выполнено!\n\n"
            f"{reward_text(task_type, reward)} "
            "сразу начислено на Coins-баланс."
        )
    else:
        alert_text = (
            "Задание выполнено!\n\n"
            f"{reward_text(task_type, reward)} "
            f"заморожено на {HOLD_DAYS} дней."
        )

    await callback.answer(
        alert_text,
        show_alert=True,
    )

    # Обновляем список, выполненное
    # задание из него исчезнет
    await render_tasks_list(
        callback=callback,
        task_type=task_type,
        target_type=target_type,
        page=page,
    )


# =========================
# УВЕДОМЛЕНИЕ ВЛАДЕЛЬЦА
# =========================

async def notify_owner_task_finished(
    bot: Bot,
    data: dict,
):
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Мои задания",
                    callback_data="my_tasks",
                )
            ]
        ]
    )

    currency_name = (
        "Coins"
        if (
            data["task_type"]
            == TYPE_COINS
        )
        else "Stars"
    )

    try:
        await bot.send_message(
            chat_id=data["owner_id"],
            text=(
                "<b>Задание полностью "
                "выполнено</b>\n\n"

                f"<b>{data['title']}</b>\n"

                "ID задания: "
                f"<code>{data['task_id']}</code>\n"

                f"Тип оплаты: "
                f"<b>{currency_name}</b>\n\n"

                "Выполнено: "
                f"<b>{data['completed']}/"
                f"{data['maximum']}</b>\n\n"

                "Все доступные места "
                "задания заняты."
            ),
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    except (
        TelegramBadRequest,
        TelegramForbiddenError,
    ):
        pass