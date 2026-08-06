from datetime import timezone
from decimal import Decimal
from html import escape
from app.utils import emoji
from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from sqlalchemy import select, func

from app.database.db import async_session
from app.database.models import (
    User,
    Task,
    TaskCompletion,
    CoinTask,
    CoinTaskCompletion,
)


router = Router()


# =========================
# СТАТУСЫ
# =========================

STATUS_ACTIVE = "active"
STATUS_PAUSED = "paused"
STATUS_DELETED = "deleted"

COMPLETION_FROZEN = "frozen"
COMPLETION_WARNING = "warning"
COMPLETION_UNLOCKED = "unlocked"
COMPLETION_APPROVED = "approved"


# =========================
# КЛАВИАТУРА КАБИНЕТА
# =========================

cabinet_kb = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Мои задания",
                callback_data="my_tasks",
                style="primary",
                icon_custom_emoji_id="5138736582194366367",
            ),
        ],
        [
            InlineKeyboardButton(
                text="Создать задание",
                callback_data="advertise",
                style="primary",
                icon_custom_emoji_id="5801040467885822075",
            ),
        ],
        [
            InlineKeyboardButton(
                text="Пополнить баланс",
                callback_data="topup_balance",
                style="success",
                icon_custom_emoji_id="6037514847443227774",
            ),
        ],
    ]
)


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def to_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0.00")

    try:
        return Decimal(str(value))
    except (
        ValueError,
        TypeError,
        ArithmeticError,
    ):
        return Decimal("0.00")


def fmt(value) -> str:
    value = to_decimal(value)

    if value == value.to_integral():
        return str(int(value))

    text = format(
        value.normalize(),
        "f"
    )

    return text.rstrip("0").rstrip(".")


# =========================
# ОБНОВЛЕНИЕ КОНВЕРТАЦИИ STARS
# =========================

async def update_frozen_balance(
    session,
    user: User,
):
    """
    Пересчитывает pending_withdraw на основании
    активных замороженных выполнений Stars.
    """

    result = await session.execute(
        select(
            func.coalesce(
                func.sum(TaskCompletion.reward),
                0
            )
        ).where(
            TaskCompletion.user_id
            == user.telegram_id,

            TaskCompletion.status.in_([
                COMPLETION_FROZEN,
                COMPLETION_WARNING,
                COMPLETION_UNLOCKED,
            ])
        )
    )

    conversion_sum = to_decimal(
        result.scalar_one()
    )

    user.pending_withdraw = conversion_sum

    await session.flush()


# =========================
# СОЗДАНИЕ ТЕКСТА КАБИНЕТА
# =========================

async def build_cabinet_text(
    user_id: int,
    full_name: str,
) -> str | None:
    async with async_session() as session:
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
            return None

        # Пересчитываем замороженный Stars-баланс
        await update_frozen_balance(
            session=session,
            user=user,
        )

        # =========================
        # STARS — СОЗДАННЫЕ ЗАДАНИЯ
        # =========================

        stars_active_tasks = await session.scalar(
            select(
                func.count(Task.id)
            ).where(
                Task.owner_id == user_id,
                Task.status == STATUS_ACTIVE,
            )
        )

        stars_paused_tasks = await session.scalar(
            select(
                func.count(Task.id)
            ).where(
                Task.owner_id == user_id,
                Task.status == STATUS_PAUSED,
            )
        )

        stars_all_tasks = await session.scalar(
            select(
                func.count(Task.id)
            ).where(
                Task.owner_id == user_id,
                Task.status != STATUS_DELETED,
            )
        )

        # =========================
        # COINS — СОЗДАННЫЕ ЗАДАНИЯ
        # =========================

        coins_active_tasks = await session.scalar(
            select(
                func.count(CoinTask.id)
            ).where(
                CoinTask.owner_id == user_id,
                CoinTask.status == STATUS_ACTIVE,
            )
        )

        coins_paused_tasks = await session.scalar(
            select(
                func.count(CoinTask.id)
            ).where(
                CoinTask.owner_id == user_id,
                CoinTask.status == STATUS_PAUSED,
            )
        )

        coins_all_tasks = await session.scalar(
            select(
                func.count(CoinTask.id)
            ).where(
                CoinTask.owner_id == user_id,
                CoinTask.status != STATUS_DELETED,
            )
        )

        # =========================
        # STARS — ВЫПОЛНЕННЫЕ ЗАДАНИЯ
        # =========================

        stars_completed_total = await session.scalar(
            select(
                func.count(TaskCompletion.id)
            ).where(
                TaskCompletion.user_id == user_id,

                TaskCompletion.status.in_([
                    COMPLETION_FROZEN,
                    COMPLETION_WARNING,
                    COMPLETION_UNLOCKED,
                    COMPLETION_APPROVED,
                ])
            )
        )

        # =========================
        # COINS — ВЫПОЛНЕННЫЕ ЗАДАНИЯ
        # =========================

        coins_completed_total = await session.scalar(
            select(
                func.count(
                    CoinTaskCompletion.id
                )
            ).where(
                CoinTaskCompletion.user_id
                == user_id,

                CoinTaskCompletion.status
                == COMPLETION_APPROVED,
            )
        )

        # =========================
        # ПРИВОДИМ ЗНАЧЕНИЯ К INT
        # =========================

        stars_active_tasks = int(
            stars_active_tasks or 0
        )

        stars_paused_tasks = int(
            stars_paused_tasks or 0
        )

        stars_all_tasks = int(
            stars_all_tasks or 0
        )

        stars_completed_total = int(
            stars_completed_total or 0
        )

        coins_active_tasks = int(
            coins_active_tasks or 0
        )

        coins_paused_tasks = int(
            coins_paused_tasks or 0
        )

        coins_all_tasks = int(
            coins_all_tasks or 0
        )

        coins_completed_total = int(
            coins_completed_total or 0
        )

        # =========================
        # ОБЩАЯ СТАТИСТИКА
        # =========================

        active_tasks = (
            stars_active_tasks
            + coins_active_tasks
        )

        paused_tasks = (
            stars_paused_tasks
            + coins_paused_tasks
        )

        all_tasks = (
            stars_all_tasks
            + coins_all_tasks
        )

        completed_total = (
            stars_completed_total
            + coins_completed_total
        )

        # =========================
        # БАЛАНСЫ
        # =========================

        balance = to_decimal(
            user.balance
        )

        ad_balance = to_decimal(
            user.ad_balance
        )

        conversion = to_decimal(
            user.pending_withdraw
        )

        total_withdrawn = to_decimal(
            user.total_withdrawn
        )

        coin_balance = to_decimal(
            getattr(
                user,
                "coin_balance",
                0
            )
        )

        await session.commit()

    # =========================
    # ИТОГОВЫЕ БАЛАНСЫ
    # =========================

    total_balance = (
        balance
        + ad_balance
        + conversion
    )

    total_income = (
        total_balance
        + total_withdrawn
    )

    # =========================
    # ПОЛЬЗОВАТЕЛЬ
    # =========================

    safe_name = escape(
        full_name or "Пользователь"
    )

    user_link = (
        f'<a href="tg://user?id={user_id}">'
        f'{safe_name}'
        f'</a>'
    )

    # =========================
    # ТЕКСТ КАБИНЕТА
    # =========================

    return (
        f"{user_link}\n\n"

        f"<b>{emoji.s24} Ваш кабинет</b>\n"
        f"<blockquote>"
        f"{emoji.s25} <b>Мой ID:</b> <code>{user_id}</code>"
        f"</blockquote>\n"

        f"<b>{emoji.s26} Поступления Stars</b>\n"
        f"<blockquote>"
        f" Доступный баланс: <b>{fmt(balance)}</b> \n"
        f" Рекламный баланс: <b>{fmt(ad_balance)}</b> \n"
        f" В Конвертации: <b>{fmt(conversion)}</b> \n"
        f" Общий баланс: <b>{fmt(total_balance)}</b> \n"
        f" Всего поступлений: <b>{fmt(total_income)}</b> "
        f"</blockquote>\n"

        f"<b>{emoji.s27} Поступления Coins</b>\n"
        f"<blockquote>"
        f" Баланс: <b>{fmt(coin_balance)}</b> Coins"
        f"</blockquote>\n"

        f"<b>{emoji.s28} Общая статистика заданий</b>\n"
        f"<blockquote>"
        f" Активные: <b>{active_tasks}</b>\n"
        f" На паузе: <b>{paused_tasks}</b>\n"
        f" Всего создано: <b>{all_tasks}</b>\n"
        f" Всего выполнено: <b>{completed_total}</b>"
        f"</blockquote>\n"
    )


# =========================
# ОТКРЫТИЕ КАБИНЕТА СООБЩЕНИЕМ
# =========================

@router.message(
    F.text == "Кабинет"
)
async def cabinet(
    message: Message,
):
    text = await build_cabinet_text(
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
    )

    if text is None:
        return await message.answer(
            "Пользователь не найден."
        )

    await message.answer(
        text=text,
        parse_mode="HTML",
        reply_markup=cabinet_kb,
        disable_web_page_preview=True,
    )


# =========================
# ВОЗВРАТ В КАБИНЕТ ИНЛАЙН-КНОПКОЙ
# =========================

@router.callback_query(
    F.data == "cabinet"
)
async def cabinet_callback(
    callback: CallbackQuery,
):
    text = await build_cabinet_text(
        user_id=callback.from_user.id,
        full_name=callback.from_user.full_name,
    )

    if text is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True,
        )

    try:
        await callback.message.edit_text(
            text=text,
            parse_mode="HTML",
            reply_markup=cabinet_kb,
            disable_web_page_preview=True,
        )

    except TelegramBadRequest as error:
        error_text = str(error).lower()

        if (
            "message is not modified"
            not in error_text
        ):
            await callback.message.answer(
                text=text,
                parse_mode="HTML",
                reply_markup=cabinet_kb,
                disable_web_page_preview=True,
            )

    await callback.answer()