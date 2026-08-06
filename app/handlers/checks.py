from __future__ import annotations

import hashlib
import hmac
import secrets
from app.utils import emoji
from datetime import datetime, timedelta, timezone
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_DOWN,
    ROUND_HALF_UP,
)
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedPhoto,
    InputTextMessageContent,
    KeyboardButton,
    KeyboardButtonRequestUsers,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.db import async_session
from app.database.models import User
from app.database.checks_models import (
    CoinCheck,
    CoinCheckClaimAttempt,
)


router = Router(
    name="personal_coin_checks"
)


# =========================
# КОНСТАНТЫ
# =========================

MIN_CHECK_AMOUNT = Decimal("10.00")
COMMISSION_PERCENT = Decimal("4.00")
COMMISSION_RATE = Decimal("0.04")

MONEY_STEP = Decimal("0.01")

STATUS_ACTIVE = "active"
STATUS_CLAIMED = "claimed"
STATUS_DELETED = "deleted"

REQUEST_USER_ID = 9101


# Один и тот же inline-запрос Telegram может прислать несколько раз.
# Кэш не позволяет случайно создать несколько одинаковых чеков.
QUICK_INLINE_CACHE_SECONDS = 120

quick_inline_cache: dict[
    tuple[int, str],
    tuple[int, datetime],
] = {}


# =========================
# FSM
# =========================

class CheckState(StatesGroup):
    waiting_amount = State()

    waiting_comment = State()
    waiting_password = State()
    waiting_image = State()
    waiting_bound_user = State()

    waiting_claim_password = State()


# =========================
# DECIMAL HELPERS
# =========================

def to_decimal(
    value,
) -> Decimal:
    if value is None:
        return Decimal("0.00")

    try:
        return Decimal(
            str(value)
        ).quantize(
            MONEY_STEP,
            rounding=ROUND_HALF_UP,
        )

    except (
        InvalidOperation,
        ValueError,
        TypeError,
    ):
        return Decimal("0.00")


def fmt(
    value,
) -> str:
    value = to_decimal(value)

    if value == value.to_integral():
        return str(int(value))

    return (
        format(value.normalize(), "f")
        .rstrip("0")
        .rstrip(".")
    )


def calculate_commission(
    amount: Decimal,
) -> Decimal:
    return (
        amount
        * COMMISSION_RATE
    ).quantize(
        MONEY_STEP,
        rounding=ROUND_HALF_UP,
    )


def calculate_total(
    amount: Decimal,
) -> Decimal:
    return (
        amount
        + calculate_commission(amount)
    ).quantize(
        MONEY_STEP,
        rounding=ROUND_HALF_UP,
    )


def calculate_max_amount(
    balance: Decimal,
) -> Decimal:
    amount = (
        balance
        / (
            Decimal("1.00")
            + COMMISSION_RATE
        )
    ).quantize(
        MONEY_STEP,
        rounding=ROUND_DOWN,
    )

    while (
        amount > Decimal("0")
        and calculate_total(amount) > balance
    ):
        amount -= MONEY_STEP

    return max(
        amount,
        Decimal("0.00"),
    )


# =========================
# TIME
# =========================

def now_utc() -> datetime:
    return datetime.now(
        timezone.utc
    )


# =========================
# PASSWORD
# =========================

def create_password_hash(
    password: str,
) -> str:
    salt = secrets.token_hex(16)

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        200_000,
    ).hex()

    return f"{salt}${digest}"


def verify_password(
    password: str,
    saved_hash: str,
) -> bool:
    try:
        salt, expected = (
            saved_hash.split("$", 1)
        )

    except ValueError:
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        200_000,
    ).hex()

    return hmac.compare_digest(
        actual,
        expected,
    )


# =========================
# SAFE EDIT
# =========================

async def safe_edit(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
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

        if "message is not modified" in error_text:
            return

        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


# =========================
# DATABASE HELPERS
# =========================

async def get_user(
    user_id: int,
) -> User | None:
    async with async_session() as session:
        result = await session.execute(
            select(User).where(
                User.telegram_id == user_id
            )
        )

        return result.scalar_one_or_none()


async def get_user_balance(
    user_id: int,
) -> Decimal | None:
    user = await get_user(user_id)

    if user is None:
        return None

    return to_decimal(
        getattr(
            user,
            "coin_balance",
            0,
        )
    )


async def get_check(
    check_id: int,
) -> CoinCheck | None:
    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck).where(
                CoinCheck.id == check_id
            )
        )

        return result.scalar_one_or_none()


async def get_check_by_token(
    token: str,
) -> CoinCheck | None:
    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck).where(
                CoinCheck.token == token
            )
        )

        return result.scalar_one_or_none()


async def get_bot_username(
    bot: Bot,
) -> str:
    bot_info = await bot.get_me()

    return bot_info.username


async def build_check_link(
    bot: Bot,
    token: str,
) -> str:
    username = await get_bot_username(bot)

    return (
        f"https://t.me/{username}"
        f"?start=check_{token}"
    )


# =========================
# MAIN KEYBOARD
# =========================

def checks_main_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Персональные чеки",
                    callback_data="checks:personal",
                    style="primary",
                    icon_custom_emoji_id="5318862055980177086",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад в кабинет",
                    callback_data="cabinet",
                    icon_custom_emoji_id="5141271519137105905",
                )
            ],
        ]
    )


def personal_checks_keyboard(
    checks: list[CoinCheck],
):
    keyboard = [
        [
            InlineKeyboardButton(
                text="Создать чек",
                callback_data="checks:create",
                icon_custom_emoji_id="5319073291061730002",
            )
        ]
    ]

    for check in checks:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"Чек #{check.id} — "
                    f"{fmt(check.amount)} Coins"
                ),
                callback_data=(
                    f"checks:view:{check.id}"
                ),
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="Назад",
            callback_data="checks:menu",
            icon_custom_emoji_id="5141271519137105905",
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


# =========================
# AMOUNT KEYBOARD
# =========================

def amount_keyboard(
    balance: Decimal,
):
    max_amount = calculate_max_amount(
        balance
    )

    keyboard = []

    if max_amount >= MIN_CHECK_AMOUNT:
        keyboard.append([
            InlineKeyboardButton(
                text=(
                    f"Максимум "
                    f"{fmt(max_amount)} Coins"
                ),
                callback_data="checks:amount:max",
            ),
            InlineKeyboardButton(
                text=(
                    f"Минимум "
                    f"{fmt(MIN_CHECK_AMOUNT)} Coins"
                ),
                callback_data="checks:amount:min",
            ),
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="Назад",
            callback_data="checks:personal",
            icon_custom_emoji_id="5141271519137105905",
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


def confirm_create_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Создать чек",
                    callback_data="checks:confirm",
                    style="success",
                    icon_custom_emoji_id="5319073291061730002",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="checks:personal",
                    style="danger",
                    icon_custom_emoji_id="5319260826513742496",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Изменить сумму",
                    callback_data="checks:create",
                    icon_custom_emoji_id="5318863168376709909",
                    style="primary",
                )
            ],
        ]
    )


# =========================
# MANAGE KEYBOARD
# =========================

def manage_check_keyboard(
    check: CoinCheck,
    link: str,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Отправить чек",
                    icon_custom_emoji_id="5319073291061730002",
                    style="success",
                    switch_inline_query=f"check_{check.token}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Копировать ссылку",
                    copy_text=CopyTextButton(
                        text=link,
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text=(
                        "Изменить комментарий"
                        if check.comment
                        else "Добавить комментарий"
                    ),
                    icon_custom_emoji_id="5904248647972820334",
                    callback_data=f"checks:comment:{check.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=(
                        "Изменить картинку"
                        if check.image_file_id
                        else "Добавить картинку"
                    ),
                    icon_custom_emoji_id="6039779802741739617",
                    callback_data=f"checks:image:{check.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Уведомления",
                    icon_custom_emoji_id=(
                        "5800692549765042288"
                        if check.notifications_enabled
                        else "5800887979366944343"
                    ),
                    callback_data=f"checks:notifications:{check.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Реферальная система",
                    icon_custom_emoji_id=(
                        "5800692549765042288"
                        if check.referral_enabled
                        else "5800887979366944343"
                    ),
                    callback_data=f"checks:referral:{check.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Удалить чек",
                    callback_data=f"checks:delete_ask:{check.id}",
                    style="danger",
                    icon_custom_emoji_id="5319260826513742496",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="checks:personal",
                    icon_custom_emoji_id="5141271519137105905",
                    style="primary",
                )
            ],
        ]
    )


def delete_confirm_keyboard(
    check_id: int,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, удалить",
                    style="danger",
                    callback_data=(
                        f"checks:delete:{check_id}"
                    ),
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    style="primary",
                    callback_data=(
                        f"checks:view:{check_id}"
                    ),
                ),
            ]
        ]
    )


# =========================
# CLAIM KEYBOARD
# =========================

def activate_check_keyboard(
    check_id: int,
    amount: Decimal,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=(
                        f"Получить "
                        f"{fmt(amount)} Coins"
                    ),
                    callback_data=(
                        f"checks:claim:{check_id}"
                    ),
                )
            ]
        ]
    )


# =========================
# USER PICKER
# =========================

def user_picker_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="Выбрать пользователя",
                    request_users=(
                        KeyboardButtonRequestUsers(
                            request_id=REQUEST_USER_ID,
                            user_is_bot=False,
                            max_quantity=1,
                            request_name=True,
                            request_username=True,
                        )
                    ),
                )
            ],
            [
                KeyboardButton(
                    text="Отмена"
                )
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


# =========================
# CHECK TEXT
# =========================

def build_manage_text(
    check: CoinCheck,
    link: str,
):
    comment = (
        escape(check.comment)
        if check.comment
        else "не добавлен"
    )

    password = (
        "установлен"
        if check.password_hash
        else "не установлен"
    )

    bound_user = (
        f"<code>{check.bound_user_id}</code>"
        if check.bound_user_id
        else "не установлен"
    )

    return (
        f"{emoji.s31}<b>Персональный Coins-чек</b>\n\n"

        f"Сумма: "
        f"<b>{fmt(check.amount)} Coins</b>\n"

        f"Комиссия: "
        f"<b>{fmt(check.commission)} Coins</b>\n"

        f"Комментарий: "
        f"<b>{comment}</b>\n"

        f"Пароль: "
        f"<b>{password}</b>\n"

        f"Привязка: "
        f"<b>{bound_user}</b>\n\n"

        "<b>Ссылка на чек:</b>\n"
        f"<code>{escape(link)}</code>\n\n"

        "Ссылку можно скопировать кнопкой ниже "
        "или отправить чек через inline-режим. "
        "При inline-отправке сообщение появится "
        "с подписью via @бот."
    )


def build_public_check_text(
    check: CoinCheck,
):
    text = (
        f"{emoji.s31}<b> Персональный Coins-чек</b>\n\n"

        f"Внутри чека: "
        f"<b>{fmt(check.amount)} Coins</b>\n"
    )

    if check.comment:
        text += (
            f"Комментарий: "
            f"<b>{escape(check.comment)}</b>\n"
        )

    if check.password_hash:
        text += (
            "Защита: <b>пароль</b>\n"
        )

    text += (
        "\nНажмите кнопку ниже, чтобы "
        "перейти в личные сообщения бота "
        "и активировать чек."
    )

    return text


# =========================
# ENTRY
# =========================

@router.message(
    F.text == "Чеки"
)
async def checks_entry(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        "<b>Coins-чеки</b>\n\n"

        "Чеки позволяют отправлять Coins "
        "другим пользователям прямо в сообщениях.\n\n"

        "Получатель нажимает кнопку под чеком, "
        "переходит в личные сообщения бота "
        "и активирует чек.",
        parse_mode="HTML",
        reply_markup=checks_main_keyboard(),
    )


@router.callback_query(
    F.data == "checks:menu"
)
async def checks_menu_callback(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    await safe_edit(
        callback,
        "<b>Coins-чеки</b>\n\n"

        "Создавайте персональные чеки "
        "и отправляйте их через inline-режим.\n\n"

        "После отправки в чате появится:\n"
        "<code>via @Hs7jsi_bot</code>",
        checks_main_keyboard(),
    )

    await callback.answer()


# =========================
# PERSONAL CHECKS LIST
# =========================

async def render_personal_checks(
    callback: CallbackQuery,
):
    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.creator_id
                == callback.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .order_by(
                CoinCheck.id.desc()
            )
        )

        checks = result.scalars().all()

    await safe_edit(
        callback,
        "<b>Персональные чеки</b>\n\n"

        "Здесь отображаются созданные "
        "и ещё не активированные чеки.\n\n"

        f"Активных чеков: "
        f"<b>{len(checks)}</b>",
        personal_checks_keyboard(checks),
    )


@router.callback_query(
    F.data == "checks:personal"
)
async def personal_checks(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    await render_personal_checks(
        callback
    )

    await callback.answer()


# =========================
# CREATE CHECK
# =========================

@router.callback_query(
    F.data == "checks:create"
)
async def create_check_start(
    callback: CallbackQuery,
    state: FSMContext,
):
    balance = await get_user_balance(
        callback.from_user.id
    )

    if balance is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True,
        )

    max_amount = calculate_max_amount(
        balance
    )

    if max_amount < MIN_CHECK_AMOUNT:
        return await callback.answer(
            "Недостаточно Coins для создания чека "
            "с учётом комиссии.",
            show_alert=True,
        )

    await state.clear()

    await state.set_state(
        CheckState.waiting_amount
    )

    await safe_edit(
        callback,
        "<b>Создание персонального чека</b>\n\n"

        f"Ваш баланс: "
        f"<b>{fmt(balance)} Coins</b>\n"

        f"Минимальная сумма: "
        f"<b>{fmt(MIN_CHECK_AMOUNT)} Coins</b>\n"

        f"Максимальная сумма с учётом комиссии: "
        f"<b>{fmt(max_amount)} Coins</b>\n\n"

        "Введите сумму чека:",
        amount_keyboard(balance),
    )

    await callback.answer()


async def process_check_amount(
    event: Message | CallbackQuery,
    state: FSMContext,
    raw_amount: str,
):
    balance = await get_user_balance(
        event.from_user.id
    )

    if balance is None:
        text = "Пользователь не найден."

        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                text,
                show_alert=True,
            )

        return await event.answer(text)

    try:
        amount = Decimal(
            raw_amount
            .replace(",", ".")
            .strip()
        ).quantize(
            MONEY_STEP,
            rounding=ROUND_HALF_UP,
        )

    except (
        InvalidOperation,
        ValueError,
        TypeError,
    ):
        text = "Введите корректную сумму."

        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                text,
                show_alert=True,
            )

        return await event.answer(text)

    if amount < MIN_CHECK_AMOUNT:
        text = (
            f"Минимальная сумма чека: "
            f"{fmt(MIN_CHECK_AMOUNT)} Coins."
        )

        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                text,
                show_alert=True,
            )

        return await event.answer(text)

    check_commission = (
        calculate_commission(amount)
    )

    total_debit = (
        amount
        + check_commission
    )

    if total_debit > balance:
        text = (
            "Недостаточно Coins с учётом комиссии.\n\n"

            f"Сумма чека: "
            f"{fmt(amount)} Coins\n"

            f"Комиссия: "
            f"{fmt(check_commission)} Coins\n"

            f"Всего нужно: "
            f"{fmt(total_debit)} Coins\n"

            f"Баланс: "
            f"{fmt(balance)} Coins"
        )

        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                text,
                show_alert=True,
            )

        return await event.answer(text)

    await state.update_data(
        amount=str(amount),
        commission=str(
            check_commission
        ),
        total_debit=str(
            total_debit
        ),
    )

    text = (
        "<b>Проверка данных</b>\n\n"

        f"Сумма чека: "
        f"<b>{fmt(amount)} Coins</b>\n"

        f"Комиссия 4%: "
        f"<b>{fmt(check_commission)} Coins</b>\n"

        f"Всего будет списано: "
        f"<b>{fmt(total_debit)} Coins</b>\n\n"

        "Подтвердите создание чека."
    )

    if isinstance(
        event,
        CallbackQuery,
    ):
        await safe_edit(
            event,
            text,
            confirm_create_keyboard(),
        )

        await event.answer()

    else:
        await event.answer(
            text,
            parse_mode="HTML",
            reply_markup=confirm_create_keyboard(),
        )


@router.message(
    CheckState.waiting_amount
)
async def receive_check_amount(
    message: Message,
    state: FSMContext,
):
    await process_check_amount(
        message,
        state,
        message.text or "",
    )


@router.callback_query(
    F.data.in_({
        "checks:amount:min",
        "checks:amount:max",
    })
)
async def amount_shortcut(
    callback: CallbackQuery,
    state: FSMContext,
):
    balance = await get_user_balance(
        callback.from_user.id
    )

    if balance is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True,
        )

    if callback.data == "checks:amount:min":
        amount = MIN_CHECK_AMOUNT

    else:
        amount = calculate_max_amount(
            balance
        )

    await process_check_amount(
        callback,
        state,
        str(amount),
    )


@router.callback_query(
    F.data == "checks:confirm"
)
async def confirm_create_check(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
):
    data = await state.get_data()

    amount = to_decimal(
        data.get("amount")
    )

    check_commission = to_decimal(
        data.get("commission")
    )

    total_debit = to_decimal(
        data.get("total_debit")
    )

    if (
        amount < MIN_CHECK_AMOUNT
        or total_debit <= Decimal("0")
    ):
        return await callback.answer(
            "Данные чека потеряны. "
            "Начните создание заново.",
            show_alert=True,
        )

    async with async_session() as session:
        result = await session.execute(
            select(User)
            .where(
                User.telegram_id
                == callback.from_user.id
            )
            .with_for_update()
        )

        user = result.scalar_one_or_none()

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True,
            )

        balance = to_decimal(
            getattr(
                user,
                "coin_balance",
                0,
            )
        )

        if balance < total_debit:
            return await callback.answer(
                "Недостаточно Coins.",
                show_alert=True,
            )

        user.coin_balance = (
            balance
            - total_debit
        )

        check = CoinCheck(
            token=secrets.token_urlsafe(36),
            creator_id=callback.from_user.id,
            amount=amount,
            commission=check_commission,
            total_debit=total_debit,
            status=STATUS_ACTIVE,
            notifications_enabled=True,
            referral_enabled=False,
        )

        session.add(check)

        await session.flush()

        check_id = check.id
        token = check.token

        await session.commit()

    await state.clear()

    created_check = await get_check(
        check_id
    )

    if created_check is None:
        return await callback.answer(
            "Ошибка создания чека.",
            show_alert=True,
        )

    link = await build_check_link(
        bot,
        token,
    )

    await safe_edit(
        callback,
        build_manage_text(
            created_check,
            link,
        ),
        manage_check_keyboard(
            created_check,
            link,
        ),
    )

    await callback.answer(
        "Чек успешно создан."
    )


# =========================
# VIEW CHECK
# =========================

@router.callback_query(
    F.data.startswith("checks:view:")
)
async def view_check(
    callback: CallbackQuery,
    bot: Bot,
):
    try:
        check_id = int(
            callback.data.rsplit(
                ":",
                1,
            )[1]
        )

    except ValueError:
        return await callback.answer(
            "Ошибка чека.",
            show_alert=True,
        )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
        or check.status
        != STATUS_ACTIVE
    ):
        return await callback.answer(
            "Чек не найден или уже неактивен.",
            show_alert=True,
        )

    link = await build_check_link(
        bot,
        check.token,
    )

    await safe_edit(
        callback,
        build_manage_text(
            check,
            link,
        ),
        manage_check_keyboard(
            check,
            link,
        ),
    )

    await callback.answer()


# =========================
# COMMENT
# =========================

@router.callback_query(
    F.data.startswith("checks:comment:")
)
async def ask_comment(
    callback: CallbackQuery,
    state: FSMContext,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
        or check.status
        != STATUS_ACTIVE
    ):
        return await callback.answer(
            "Чек не найден.",
            show_alert=True,
        )

    await state.set_state(
        CheckState.waiting_comment
    )

    await state.update_data(
        edit_check_id=check_id
    )

    await safe_edit(
        callback,
        "<b>Введите комментарий к чеку</b>\n\n"

        "Максимальная длина — 500 символов.\n"

        "Чтобы удалить комментарий, "
        "отправьте <code>-</code>.",
    )

    await callback.answer()


@router.message(
    CheckState.waiting_comment
)
async def save_comment(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    check_id = int(
        data.get("edit_check_id")
    )

    comment = (
        message.text or ""
    ).strip()

    if len(comment) > 500:
        return await message.answer(
            "Комментарий не должен быть "
            "длиннее 500 символов."
        )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == message.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            await state.clear()

            return await message.answer(
                "Чек не найден."
            )

        check.comment = (
            None
            if comment == "-"
            else comment
        )

        await session.commit()

    await state.clear()

    await message.answer(
        "Комментарий обновлён.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Открыть чек",
                        callback_data=(
                            f"checks:view:{check_id}"
                        ),
                    )
                ]
            ]
        ),
    )


# =========================
# IMAGE
# =========================

@router.callback_query(
    F.data.startswith("checks:image:")
)
async def ask_check_image(
    callback: CallbackQuery,
    state: FSMContext,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
    ):
        return await callback.answer(
            "Чек не найден.",
            show_alert=True,
        )

    await state.set_state(
        CheckState.waiting_image
    )

    await state.update_data(
        edit_check_id=check_id
    )

    await safe_edit(
        callback,
        "<b>Отправьте изображение для чека</b>\n\n"

        "В отправленном сообщении будет "
        "показываться эта картинка, сумма Coins "
        "и кнопка активации.\n\n"

        "Чтобы удалить изображение, "
        "отправьте <code>-</code>.",
    )

    await callback.answer()


@router.message(
    CheckState.waiting_image
)
async def save_check_image(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    check_id = int(
        data.get("edit_check_id")
    )

    if message.photo:
        image_file_id = (
            message.photo[-1].file_id
        )

    elif (
        message.text or ""
    ).strip() == "-":
        image_file_id = None

    else:
        return await message.answer(
            "Отправьте фотографию или символ - "
            "для удаления картинки."
        )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == message.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            await state.clear()

            return await message.answer(
                "Чек не найден."
            )

        check.image_file_id = (
            image_file_id
        )

        await session.commit()

    await state.clear()

    await message.answer(
        "Картинка чека обновлена.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Открыть чек",
                        callback_data=(
                            f"checks:view:{check_id}"
                        ),
                    )
                ]
            ]
        ),
    )


# =========================
# PASSWORD
# =========================

@router.callback_query(
    F.data.startswith("checks:password:")
)
async def ask_check_password(
    callback: CallbackQuery,
    state: FSMContext,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
    ):
        return await callback.answer(
            "Чек не найден.",
            show_alert=True,
        )

    await state.set_state(
        CheckState.waiting_password
    )

    await state.update_data(
        edit_check_id=check_id
    )

    await safe_edit(
        callback,
        "<b>Введите пароль для чека</b>\n\n"

        "Минимум 4 символа.\n"
        "Максимум 64 символа.\n\n"

        "Чтобы удалить пароль, "
        "отправьте <code>-</code>.",
    )

    await callback.answer()


@router.message(
    CheckState.waiting_password
)
async def save_check_password(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    check_id = int(
        data.get("edit_check_id")
    )

    password = (
        message.text or ""
    ).strip()

    if (
        password != "-"
        and not 4 <= len(password) <= 64
    ):
        return await message.answer(
            "Пароль должен содержать "
            "от 4 до 64 символов."
        )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == message.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            await state.clear()

            return await message.answer(
                "Чек не найден."
            )

        check.password_hash = (
            None
            if password == "-"
            else create_password_hash(
                password
            )
        )

        await session.commit()

    await state.clear()

    await message.answer(
        "Пароль чека обновлён.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Открыть чек",
                        callback_data=(
                            f"checks:view:{check_id}"
                        ),
                    )
                ]
            ]
        ),
    )


# =========================
# BOUND USER
# =========================

@router.callback_query(
    F.data.startswith("checks:bind:")
)
async def ask_bound_user(
    callback: CallbackQuery,
    state: FSMContext,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
    ):
        return await callback.answer(
            "Чек не найден.",
            show_alert=True,
        )

    await state.set_state(
        CheckState.waiting_bound_user
    )

    await state.update_data(
        edit_check_id=check_id
    )

    await callback.message.answer(
        "<b>Привязка чека</b>\n\n"

        "Выберите пользователя через кнопку ниже.\n\n"

        "После привязки активировать чек сможет "
        "только выбранный пользователь.",
        parse_mode="HTML",
        reply_markup=user_picker_keyboard(),
    )

    await callback.answer()


@router.message(
    CheckState.waiting_bound_user,
    F.users_shared,
)
async def save_bound_user(
    message: Message,
    state: FSMContext,
):
    shared = message.users_shared

    if (
        shared.request_id
        != REQUEST_USER_ID
    ):
        return

    if not shared.users:
        return await message.answer(
            "Пользователь не выбран."
        )

    selected_user_id = (
        shared.users[0].user_id
    )

    if (
        selected_user_id
        == message.from_user.id
    ):
        return await message.answer(
            "Нельзя привязать чек к себе."
        )

    data = await state.get_data()

    check_id = int(
        data.get("edit_check_id")
    )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == message.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            await state.clear()

            return await message.answer(
                "Чек не найден.",
                reply_markup=ReplyKeyboardRemove(),
            )

        check.bound_user_id = (
            selected_user_id
        )

        await session.commit()

    await state.clear()

    await message.answer(
        "Чек привязан к пользователю.",
        reply_markup=ReplyKeyboardRemove(),
    )

    await message.answer(
        "Управление чеком:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Открыть чек",
                        callback_data=(
                            f"checks:view:{check_id}"
                        ),
                    )
                ]
            ]
        ),
    )


@router.message(
    CheckState.waiting_bound_user,
    F.text == "Отмена",
)
async def cancel_bound_user(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    check_id = data.get(
        "edit_check_id"
    )

    await state.clear()

    await message.answer(
        "Привязка отменена.",
        reply_markup=ReplyKeyboardRemove(),
    )

    if check_id:
        await message.answer(
            "Управление чеком:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Открыть чек",
                            callback_data=(
                                f"checks:view:{check_id}"
                            ),
                        )
                    ]
                ]
            ),
        )


# =========================
# NOTIFICATIONS
# =========================

@router.callback_query(
    F.data.startswith(
        "checks:notifications:"
    )
)
async def toggle_notifications(
    callback: CallbackQuery,
    bot: Bot,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == callback.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            return await callback.answer(
                "Чек не найден.",
                show_alert=True,
            )

        check.notifications_enabled = (
            not check.notifications_enabled
        )

        await session.commit()

    check = await get_check(
        check_id
    )

    link = await build_check_link(
        bot,
        check.token,
    )

    await safe_edit(
        callback,
        build_manage_text(
            check,
            link,
        ),
        manage_check_keyboard(
            check,
            link,
        ),
    )

    await callback.answer(
        (
            "Уведомления включены."
            if check.notifications_enabled
            else "Уведомления выключены."
        ),
        show_alert=True,
    )


# =========================
# REFERRAL
# =========================

@router.callback_query(
    F.data.startswith("checks:referral:")
)
async def toggle_referral(
    callback: CallbackQuery,
    bot: Bot,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == callback.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            return await callback.answer(
                "Чек не найден.",
                show_alert=True,
            )

        check.referral_enabled = (
            not check.referral_enabled
        )

        await session.commit()

    check = await get_check(
        check_id
    )

    link = await build_check_link(
        bot,
        check.token,
    )

    await safe_edit(
        callback,
        build_manage_text(
            check,
            link,
        ),
        manage_check_keyboard(
            check,
            link,
        ),
    )

    await callback.answer(
        (
            "Реферальная система включена."
            if check.referral_enabled
            else "Реферальная система выключена."
        ),
        show_alert=True,
    )


# =========================
# DELETE
# =========================

@router.callback_query(
    F.data.startswith("checks:delete_ask:")
)
async def ask_delete_check(
    callback: CallbackQuery,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.creator_id
        != callback.from_user.id
        or check.status
        != STATUS_ACTIVE
    ):
        return await callback.answer(
            "Чек не найден.",
            show_alert=True,
        )

    await safe_edit(
        callback,
        "<b>Удалить чек?</b>\n\n"

        f"На баланс будет возвращено "
        f"<b>{fmt(check.amount)} Coins</b>.\n\n"

        f"Комиссия "
        f"<b>{fmt(check.commission)} Coins</b> "
        "не возвращается.",
        delete_confirm_keyboard(
            check_id
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("checks:delete:")
)
async def delete_check(
    callback: CallbackQuery,
):
    check_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    async with async_session() as session:
        result = await session.execute(
            select(CoinCheck)
            .where(
                CoinCheck.id == check_id,

                CoinCheck.creator_id
                == callback.from_user.id,

                CoinCheck.status
                == STATUS_ACTIVE,
            )
            .with_for_update()
        )

        check = result.scalar_one_or_none()

        if check is None:
            return await callback.answer(
                "Чек уже активирован, удалён "
                "или не найден.",
                show_alert=True,
            )

        user_result = await session.execute(
            select(User)
            .where(
                User.telegram_id
                == callback.from_user.id
            )
            .with_for_update()
        )

        user = user_result.scalar_one_or_none()

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True,
            )

        refund = to_decimal(
            check.amount
        )

        user.coin_balance = (
            to_decimal(
                getattr(
                    user,
                    "coin_balance",
                    0,
                )
            )
            + refund
        )

        check.status = STATUS_DELETED

        await session.commit()

    await callback.answer(
        f"Чек удалён. Возвращено "
        f"{fmt(refund)} Coins.",
        show_alert=True,
    )

    await render_personal_checks(
        callback
    )



# =========================
# QUICK INLINE CHECK
# =========================

def normalize_quick_amount(
    raw_value: str,
) -> Decimal | None:
    try:
        amount = Decimal(
            raw_value
            .replace(",", ".")
            .strip()
        ).quantize(
            MONEY_STEP,
            rounding=ROUND_HALF_UP,
        )

    except (
        InvalidOperation,
        ValueError,
        TypeError,
    ):
        return None

    if amount < MIN_CHECK_AMOUNT:
        return None

    return amount


async def create_quick_inline_check(
    user_id: int,
    amount: Decimal,
) -> tuple[CoinCheck | None, str | None]:
    cache_key = (
        user_id,
        str(amount),
    )

    cached = quick_inline_cache.get(
        cache_key
    )

    if cached is not None:
        cached_check_id, cached_at = cached

        if (
            now_utc() - cached_at
            <= timedelta(
                seconds=QUICK_INLINE_CACHE_SECONDS
            )
        ):
            cached_check = await get_check(
                cached_check_id
            )

            if (
                cached_check is not None
                and cached_check.status
                == STATUS_ACTIVE
            ):
                return (
                    cached_check,
                    None,
                )

        quick_inline_cache.pop(
            cache_key,
            None,
        )

    check_commission = calculate_commission(
        amount
    )

    total_debit = calculate_total(
        amount
    )

    async with async_session() as session:
        result = await session.execute(
            select(User)
            .where(
                User.telegram_id == user_id
            )
            .with_for_update()
        )

        user = result.scalar_one_or_none()

        if user is None:
            return (
                None,
                "Сначала запустите бота через /start.",
            )

        balance = to_decimal(
            getattr(
                user,
                "coin_balance",
                0,
            )
        )

        if balance < total_debit:
            return (
                None,
                (
                    "Недостаточно Coins. "
                    f"Нужно {fmt(total_debit)}, "
                    f"баланс {fmt(balance)}."
                ),
            )

        user.coin_balance = (
            balance
            - total_debit
        )

        check = CoinCheck(
            token=secrets.token_urlsafe(36),
            creator_id=user_id,
            amount=amount,
            commission=check_commission,
            total_debit=total_debit,
            status=STATUS_ACTIVE,
            notifications_enabled=True,
            referral_enabled=False,
        )

        session.add(
            check
        )

        await session.flush()

        check_id = check.id

        await session.commit()

    created_check = await get_check(
        check_id
    )

    if created_check is None:
        return (
            None,
            "Не удалось создать чек.",
        )

    quick_inline_cache[
        cache_key
    ] = (
        created_check.id,
        now_utc(),
    )

    return (
        created_check,
        None,
    )


def quick_check_hint_result(
    bot_username: str,
):
    return InlineQueryResultArticle(
        id="quick_check_hint",
        title="Быстро создать Coins-чек",
        description=(
            "Введите сумму после username бота, "
            "например: 10"
        ),
        input_message_content=InputTextMessageContent(
            message_text=(
                "<b>Как быстро создать чек</b>\\n\\n"
                f"Введите: <code>@{bot_username} 10</code>"
            ),
            parse_mode="HTML",
        ),
    )


# =========================
# INLINE SEND
# =========================

@router.inline_query()
async def inline_send_or_create_check(
    inline_query: InlineQuery,
    bot: Bot,
):
    query = (
        inline_query.query
        or ""
    ).strip()

    bot_username = await get_bot_username(
        bot
    )

    # =============================================
    # ГОТОВЫЙ ЧЕК: @bot check_TOKEN
    # =============================================

    if query.startswith("check_"):
        token = (
            query
            .removeprefix("check_")
            .strip()
        )

        if not token:
            return await inline_query.answer(
                results=[],
                cache_time=1,
                is_personal=True,
            )

        check = await get_check_by_token(
            token
        )

        if (
            check is None
            or check.status
            != STATUS_ACTIVE
            or check.creator_id
            != inline_query.from_user.id
        ):
            return await inline_query.answer(
                results=[],
                cache_time=1,
                is_personal=True,
            )

    # =============================================
    # БЫСТРОЕ СОЗДАНИЕ: @bot 10
    # =============================================

    else:
        if not query:
            return await inline_query.answer(
                results=[
                    quick_check_hint_result(
                        bot_username
                    )
                ],
                cache_time=1,
                is_personal=True,
            )

        amount = normalize_quick_amount(
            query
        )

        if amount is None:
            return await inline_query.answer(
                results=[
                    InlineQueryResultArticle(
                        id="quick_check_invalid",
                        title=(
                            f"Минимальная сумма — "
                            f"{fmt(MIN_CHECK_AMOUNT)} Coins"
                        ),
                        description=(
                            "Введите только сумму, "
                            "например: 10"
                        ),
                        input_message_content=(
                            InputTextMessageContent(
                                message_text=(
                                    "<b>❌ Неверная сумма</b>\\n\\n"
                                    f"Минимум: "
                                    f"<b>{fmt(MIN_CHECK_AMOUNT)} Coins</b>"
                                ),
                                parse_mode="HTML",
                            )
                        ),
                    )
                ],
                cache_time=1,
                is_personal=True,
            )

        check, error = (
            await create_quick_inline_check(
                user_id=inline_query.from_user.id,
                amount=amount,
            )
        )

        if check is None:
            return await inline_query.answer(
                results=[
                    InlineQueryResultArticle(
                        id="quick_check_error",
                        title="Не удалось создать чек",
                        description=error or "Ошибка",
                        input_message_content=(
                            InputTextMessageContent(
                                message_text=(
                                    "<b>❌ Чек не создан</b>\\n\\n"
                                    f"{escape(error or 'Ошибка')}"
                                ),
                                parse_mode="HTML",
                            )
                        ),
                    )
                ],
                cache_time=1,
                is_personal=True,
            )

    link = await build_check_link(
        bot,
        check.token,
    )

    caption = build_public_check_text(
        check
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=(
                        f"Получить "
                        f"{fmt(check.amount)} Coins"
                    ),
                    url=link,
                )
            ],
            [
                InlineKeyboardButton(
                    text="Копировать ссылку",
                    copy_text=CopyTextButton(
                        text=link,
                    ),
                )
            ],
        ]
    )

    if check.image_file_id:
        result = InlineQueryResultCachedPhoto(
            id=f"coin_check_{check.id}",
            photo_file_id=check.image_file_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    else:
        result = InlineQueryResultArticle(
            id=f"coin_check_{check.id}",
            title=(
                f"Чек на "
                f"{fmt(check.amount)} Coins"
            ),
            description=(
                f"Отправить чек на "
                f"{fmt(check.amount)} Coins"
            ),
            input_message_content=(
                InputTextMessageContent(
                    message_text=caption,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            ),
            reply_markup=keyboard,
        )

    await inline_query.answer(
        results=[result],
        cache_time=1,
        is_personal=True,
    )


# =========================
# OPEN CHECK DEEP LINK
# =========================

@router.message(
    CommandStart(deep_link=True),
    F.text.startswith("/start check_"),
)
async def open_check_link(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    token = (
        message.text
        .split("check_", 1)[1]
        .strip()
    )

    check = await get_check_by_token(
        token
    )

    if (
        check is None
        or check.status
        != STATUS_ACTIVE
    ):
        return await message.answer(
            "Этот чек не найден, удалён "
            "или уже активирован."
        )

    if (
        check.creator_id
        == message.from_user.id
    ):
        return await message.answer(
            "Нельзя активировать "
            "собственный чек."
        )

    if (
        check.bound_user_id is not None
        and check.bound_user_id
        != message.from_user.id
    ):
        return await message.answer(
            "Этот чек предназначен "
            "для другого пользователя."
        )

    text = (
        f"{emoji.s31}<b> Вам отправили Coins-чек</b>\n\n"

        f"Сумма: "
        f"<b>{fmt(check.amount)} Coins</b>\n"
    )

    if check.comment:
        text += (
            f"Комментарий: "
            f"<b>{escape(check.comment)}</b>\n"
        )

    if check.password_hash:
        text += (
            "Защита: <b>требуется пароль</b>\n"
        )

    text += (
        "\nНажмите кнопку ниже, "
        "чтобы активировать чек."
    )

    keyboard = activate_check_keyboard(
        check.id,
        check.amount,
    )

    if check.image_file_id:
        await message.answer_photo(
            photo=check.image_file_id,
            caption=text,
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    else:
        await message.answer(
            text,
            parse_mode="HTML",
            reply_markup=keyboard,
        )


# =========================
# CLAIM START
# =========================

@router.callback_query(
    F.data.startswith("checks:claim:")
)
async def claim_check_start(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
):
    try:
        check_id = int(
            callback.data.rsplit(
                ":",
                1,
            )[1]
        )

    except ValueError:
        return await callback.answer(
            "Ошибка чека.",
            show_alert=True,
        )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.status
        != STATUS_ACTIVE
    ):
        return await callback.answer(
            "Чек уже активирован или удалён.",
            show_alert=True,
        )

    if (
        check.creator_id
        == callback.from_user.id
    ):
        return await callback.answer(
            "Нельзя активировать "
            "собственный чек.",
            show_alert=True,
        )

    if (
        check.bound_user_id is not None
        and check.bound_user_id
        != callback.from_user.id
    ):
        return await callback.answer(
            "Этот чек предназначен "
            "для другого пользователя.",
            show_alert=True,
        )

    if check.password_hash:
        await state.set_state(
            CheckState.waiting_claim_password
        )

        await state.update_data(
            claim_check_id=check_id
        )

        await callback.message.answer(
            "Введите пароль от чека:"
        )

        return await callback.answer()

    await finish_check_claim(
        user_id=callback.from_user.id,
        check_id=check_id,
        bot=bot,
        event=callback,
    )


# =========================
# CLAIM PASSWORD
# =========================

@router.message(
    CheckState.waiting_claim_password
)
async def claim_check_password(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    data = await state.get_data()

    check_id = int(
        data.get("claim_check_id")
    )

    check = await get_check(
        check_id
    )

    if (
        check is None
        or check.status
        != STATUS_ACTIVE
    ):
        await state.clear()

        return await message.answer(
            "Чек уже неактивен."
        )

    entered_password = (
        message.text or ""
    ).strip()

    if not verify_password(
        entered_password,
        check.password_hash,
    ):
        return await message.answer(
            "Неверный пароль. "
            "Попробуйте ещё раз."
        )

    await state.clear()

    await finish_check_claim(
        user_id=message.from_user.id,
        check_id=check_id,
        bot=bot,
        event=message,
    )


# =========================
# FINISH CLAIM
# =========================

async def finish_check_claim(
    user_id: int,
    check_id: int,
    bot: Bot,
    event: CallbackQuery | Message,
):
    creator_id = None
    amount = Decimal("0.00")
    notifications_enabled = False

    try:
        async with async_session() as session:
            check_result = await session.execute(
                select(CoinCheck)
                .where(
                    CoinCheck.id == check_id
                )
                .with_for_update()
            )

            check = (
                check_result
                .scalar_one_or_none()
            )

            if (
                check is None
                or check.status
                != STATUS_ACTIVE
            ):
                raise ValueError(
                    "Чек уже активирован или удалён."
                )

            if (
                check.creator_id
                == user_id
            ):
                raise ValueError(
                    "Нельзя активировать "
                    "собственный чек."
                )

            if (
                check.bound_user_id is not None
                and check.bound_user_id
                != user_id
            ):
                raise ValueError(
                    "Этот чек предназначен "
                    "для другого пользователя."
                )

            user_result = await session.execute(
                select(User)
                .where(
                    User.telegram_id == user_id
                )
                .with_for_update()
            )

            user = (
                user_result
                .scalar_one_or_none()
            )

            if user is None:
                raise ValueError(
                    "Сначала зарегистрируйтесь "
                    "в боте через обычную команду /start."
                )

            existing_result = await session.execute(
                select(CoinCheckClaimAttempt)
                .where(
                    CoinCheckClaimAttempt.check_id
                    == check.id,

                    CoinCheckClaimAttempt.user_id
                    == user_id,

                    CoinCheckClaimAttempt.success
                    .is_(True),
                )
            )

            existing_claim = (
                existing_result
                .scalar_one_or_none()
            )

            if existing_claim is not None:
                raise ValueError(
                    "Вы уже активировали этот чек."
                )

            amount = to_decimal(
                check.amount
            )

            user.coin_balance = (
                to_decimal(
                    getattr(
                        user,
                        "coin_balance",
                        0,
                    )
                )
                + amount
            )

            if (
                check.referral_enabled
                and hasattr(
                    user,
                    "referrer_id",
                )
                and getattr(
                    user,
                    "referrer_id",
                    None,
                ) is None
            ):
                user.referrer_id = (
                    check.creator_id
                )

            claim_attempt = (
                CoinCheckClaimAttempt(
                    check_id=check.id,
                    user_id=user_id,
                    success=True,
                )
            )

            session.add(
                claim_attempt
            )

            check.status = (
                STATUS_CLAIMED
            )

            check.claimed_by = (
                user_id
            )

            check.claimed_at = (
                now_utc()
            )

            creator_id = (
                check.creator_id
            )

            notifications_enabled = (
                check.notifications_enabled
            )

            await session.commit()

    except IntegrityError:
        text = (
            "Вы уже активировали этот чек."
        )

        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                text,
                show_alert=True,
            )

        return await event.answer(text)

    except ValueError as error:
        if isinstance(
            event,
            CallbackQuery,
        ):
            return await event.answer(
                str(error),
                show_alert=True,
            )

        return await event.answer(
            str(error)
        )

    success_text = (
        "<b>Чек успешно активирован!</b>\n\n"

        f"На ваш Coins-баланс зачислено "
        f"<b>{fmt(amount)} Coins</b>."
    )

    if isinstance(
        event,
        CallbackQuery,
    ):
        await safe_edit(
            event,
            success_text,
        )

        await event.answer(
            "Coins зачислены."
        )

    else:
        await event.answer(
            success_text,
            parse_mode="HTML",
        )

    if (
        notifications_enabled
        and creator_id is not None
    ):
        try:
            username = (
                f"@{event.from_user.username}"
                if event.from_user.username
                else "отсутствует"
            )

            await bot.send_message(
                chat_id=creator_id,
                text=(
                    "<b>Ваш Coins-чек активирован</b>\n\n"

                    f"Получатель: "
                    f"<a href=\"tg://user?id={user_id}\">"
                    f"{escape(event.from_user.full_name)}"
                    f"</a>\n"

                    f"Username: "
                    f"<b>{username}</b>\n"

                    f"ID: "
                    f"<code>{user_id}</code>\n"

                    f"Сумма: "
                    f"<b>{fmt(amount)} Coins</b>"
                ),
                parse_mode="HTML",
            )

        except Exception:
            pass