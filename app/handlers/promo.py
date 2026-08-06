from __future__ import annotations

import os
import re

from datetime import (
    datetime,
    timedelta,
    timezone,
)
from decimal import (
    Decimal,
    InvalidOperation,
)
from html import escape

from aiogram import Bot, F, Router
from aiogram.enums import (
    ChatMemberStatus,
    ChatType,
)
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import (
    State,
    StatesGroup,
)
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.database.db import async_session
from app.database.models import User
from app.database.promo_models import (
    PromoActivation,
    PromoCode,
)


router = Router(
    name="promo_codes"
)


# =========================================================
# CONFIG
# =========================================================

PROMO_OWNER_ID = int(
    os.getenv(
        "PROMO_OWNER_ID",
        "0",
    )
)

CODE_RE = re.compile(
    r"^[a-zA-Zа-яА-ЯёЁ0-9_]{2,32}$"
)

DURATION_RE = re.compile(
    r"^(?P<number>\d+)(?P<unit>[mhd])$",
    re.IGNORECASE,
)


# =========================================================
# FSM
# =========================================================

class PromoCreateState(StatesGroup):
    waiting_code = State()
    waiting_reward = State()
    waiting_activation_limit = State()
    waiting_duration = State()
    waiting_subscription = State()


# =========================================================
# HELPERS
# =========================================================

def utcnow() -> datetime:
    return datetime.now(
        timezone.utc
    )


def aware_datetime(
    value: datetime | None,
) -> datetime | None:
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(
            tzinfo=timezone.utc
        )

    return value


def normalize_code(
    value: str,
) -> str:
    value = value.strip()

    if value.startswith("#"):
        value = value[1:]

    return value.lower()


def parse_duration(
    value: str,
) -> timedelta | None:
    match = DURATION_RE.fullmatch(
        value.strip()
    )

    if not match:
        return None

    number = int(
        match.group("number")
    )

    if number <= 0:
        return None

    unit = match.group("unit").lower()

    if unit == "m":
        return timedelta(
            minutes=number
        )

    if unit == "h":
        return timedelta(
            hours=number
        )

    if unit == "d":
        return timedelta(
            days=number
        )

    return None


def format_amount(
    value: Decimal,
) -> str:
    normalized = value.quantize(
        Decimal("0.01")
    )

    if normalized == normalized.to_integral():
        return str(
            int(normalized)
        )

    return format(
        normalized,
        "f",
    ).rstrip("0").rstrip(".")


def format_expiration(
    value: datetime | None,
) -> str:
    value = aware_datetime(
        value
    )

    if value is None:
        return "Без срока"

    return value.strftime(
        "%d.%m.%Y %H:%M UTC"
    )


def owner_only(
    user_id: int,
) -> bool:
    return (
        PROMO_OWNER_ID > 0
        and user_id == PROMO_OWNER_ID
    )


def promo_main_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ Создать промокод",
                    callback_data="promo:create",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📋 Список промокодов",
                    callback_data="promo:list",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🗑 Удалить промокод",
                    callback_data="promo:delete_menu",
                )
            ],
        ]
    )


def reward_type_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⭐ Stars",
                    callback_data="promo:type:stars",
                ),
                InlineKeyboardButton(
                    text="🪙 Coins",
                    callback_data="promo:type:coins",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="promo:cancel",
                )
            ],
        ]
    )


def limit_type_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👥 По активациям",
                    callback_data="promo:limit:activations",
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏱ По времени",
                    callback_data="promo:limit:time",
                )
            ],
            [
                InlineKeyboardButton(
                    text="♾ Без ограничений",
                    callback_data="promo:limit:none",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="promo:cancel",
                )
            ],
        ]
    )


def subscription_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Без обязательной подписки",
                    callback_data="promo:subscription:none",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="promo:cancel",
                )
            ],
        ]
    )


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
        if (
            "message is not modified"
            in str(error).lower()
        ):
            return

        await callback.message.answer(
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


async def user_is_subscribed(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id,
        )

        if member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
        }:
            return True

        if (
            member.status
            == ChatMemberStatus.RESTRICTED
        ):
            return bool(
                getattr(
                    member,
                    "is_member",
                    False,
                )
            )

        return False

    except Exception:
        return False


async def save_created_promo(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    async with async_session() as session:
        existing = await session.scalar(
            select(PromoCode).where(
                PromoCode.code
                == data["code"]
            )
        )

        if existing is not None:
            await state.clear()

            return await message.answer(
                "❌ Такой промокод уже существует."
            )

        promo = PromoCode(
            code=data["code"],
            owner_id=message.from_user.id,
            reward_type=data["reward_type"],
            reward_amount=Decimal(
                data["reward_amount"]
            ),
            max_activations=data.get(
                "max_activations"
            ),
            expires_at=data.get(
                "expires_at"
            ),
            required_chat_id=data.get(
                "required_chat_id"
            ),
            required_chat_title=data.get(
                "required_chat_title"
            ),
            required_chat_link=data.get(
                "required_chat_link"
            ),
            active=True,
        )

        session.add(
            promo
        )

        await session.commit()

    await state.clear()

    reward_icon = (
        "⭐"
        if data["reward_type"] == "stars"
        else "🪙"
    )

    await message.answer(
        "<b>✅ Промокод создан</b>\n\n"

        f"Код: <code>#{escape(data['code'])}</code>\n"
        f"Награда: <b>{format_amount(Decimal(data['reward_amount']))} "
        f"{reward_icon}</b>\n"
        f"Активации: <b>"
        f"{data.get('max_activations') or 'без лимита'}</b>\n"
        f"Срок: <b>{format_expiration(data.get('expires_at'))}</b>\n"
        f"Подписка: <b>"
        f"{escape(data.get('required_chat_title') or 'не требуется')}</b>",
        parse_mode="HTML",
        reply_markup=promo_main_keyboard(),
    )


async def grant_promo(
    bot: Bot,
    promo_id: int,
    user_id: int,
) -> tuple[bool, str]:
    async with async_session() as session:
        promo = await session.scalar(
            select(PromoCode)
            .where(
                PromoCode.id == promo_id
            )
            .with_for_update()
        )

        if promo is None:
            return (
                False,
                "❌ Промокод не найден.",
            )

        now = utcnow()
        expires_at = aware_datetime(
            promo.expires_at
        )

        if (
            not promo.active
            or (
                expires_at is not None
                and expires_at <= now
            )
        ):
            promo.active = False
            await session.commit()

            return (
                False,
                "❌ Срок действия промокода закончился.",
            )

        if (
            promo.max_activations is not None
            and promo.activations_count
            >= promo.max_activations
        ):
            promo.active = False
            await session.commit()

            return (
                False,
                "❌ Все активации промокода уже использованы.",
            )

        existing = await session.scalar(
            select(PromoActivation).where(
                PromoActivation.promo_id
                == promo.id,

                PromoActivation.user_id
                == user_id,
            )
        )

        if existing is not None:
            return (
                False,
                "⚠️ Вы уже активировали этот промокод.",
            )

        if promo.required_chat_id is not None:
            subscribed = await user_is_subscribed(
                bot=bot,
                chat_id=promo.required_chat_id,
                user_id=user_id,
            )

            if not subscribed:
                return (
                    False,
                    "SUBSCRIPTION_REQUIRED",
                )

        user = await session.scalar(
            select(User)
            .where(
                User.telegram_id == user_id
            )
            .with_for_update()
        )

        if user is None:
            return (
                False,
                "❌ Сначала запустите бота в личных сообщениях.",
            )

        amount = Decimal(
            promo.reward_amount
        )

        if promo.reward_type == "stars":
            user.balance = (
                Decimal(
                    user.balance or 0
                )
                + amount
            )

            reward_text = (
                f"{format_amount(amount)} ⭐"
            )

        else:
            user.coin_balance = (
                Decimal(
                    user.coin_balance or 0
                )
                + amount
            )

            reward_text = (
                f"{format_amount(amount)} Coins 🪙"
            )

        promo.activations_count += 1

        session.add(
            PromoActivation(
                promo_id=promo.id,
                user_id=user_id,
                reward_type=promo.reward_type,
                reward_amount=amount,
            )
        )

        if (
            promo.max_activations is not None
            and promo.activations_count
            >= promo.max_activations
        ):
            promo.active = False

        try:
            await session.commit()

        except IntegrityError:
            await session.rollback()

            return (
                False,
                "⚠️ Вы уже активировали этот промокод.",
            )

        return (
            True,
            (
                "<b>🎉 Промокод активирован!</b>\n\n"
                f"Начислено: <b>+{reward_text}</b>"
            ),
        )


async def show_subscription_required(
    message: Message,
    promo: PromoCode,
    user_id: int,
):
    keyboard = []

    if promo.required_chat_link:
        keyboard.append([
            InlineKeyboardButton(
                text="Подписаться",
                url=promo.required_chat_link,
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="✅ Проверить и активировать",
            callback_data=(
                f"promo:claim:{promo.id}:{user_id}"
            ),
        )
    ])

    await message.answer(
        "<b>🔒 Для активации нужна подписка</b>\n\n"

        f"Подпишитесь на "
        f"<b>{escape(promo.required_chat_title or 'канал')}</b>, "
        "затем нажмите кнопку проверки.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=keyboard
        ),
    )


# =========================================================
# OWNER MENU
# =========================================================

@router.message(
    Command("promo")
)
async def promo_owner_menu(
    message: Message,
    state: FSMContext,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    await state.clear()

    await message.answer(
        "<b>🎟 Управление промокодами</b>\n\n"
        "Создавайте промокоды для Stars или Coins, "
        "задавайте лимит активаций, срок и обязательную подписку.",
        parse_mode="HTML",
        reply_markup=promo_main_keyboard(),
    )


@router.callback_query(
    F.data == "promo:create"
)
async def promo_create(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.clear()

    await safe_edit(
        callback,
        "<b>Выберите награду промокода</b>",
        reward_type_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("promo:type:")
)
async def promo_choose_type(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    reward_type = callback.data.rsplit(
        ":",
        1,
    )[1]

    if reward_type not in {
        "stars",
        "coins",
    }:
        return await callback.answer(
            "Неверный тип.",
            show_alert=True,
        )

    await state.clear()

    await state.update_data(
        reward_type=reward_type
    )

    await state.set_state(
        PromoCreateState.waiting_code
    )

    await callback.message.answer(
        "<b>Введите название промокода</b>\n\n"
        "Можно написать с решёткой или без неё.\n"
        "Пример: <code>#новыйдень</code>",
        parse_mode="HTML",
    )

    await callback.answer()


@router.message(
    PromoCreateState.waiting_code
)
async def promo_get_code(
    message: Message,
    state: FSMContext,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    code = normalize_code(
        message.text or ""
    )

    if not CODE_RE.fullmatch(code):
        return await message.answer(
            "❌ Используйте 2–32 символа: "
            "буквы, цифры или нижнее подчёркивание."
        )

    async with async_session() as session:
        existing = await session.scalar(
            select(PromoCode.id).where(
                PromoCode.code == code
            )
        )

    if existing is not None:
        return await message.answer(
            "❌ Такой промокод уже существует."
        )

    await state.update_data(
        code=code
    )

    await state.set_state(
        PromoCreateState.waiting_reward
    )

    await message.answer(
        "<b>Введите размер награды</b>\n\n"
        "Например: <code>10000</code>",
        parse_mode="HTML",
    )


@router.message(
    PromoCreateState.waiting_reward
)
async def promo_get_reward(
    message: Message,
    state: FSMContext,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    try:
        amount = Decimal(
            (
                message.text
                or ""
            ).replace(",", ".")
        )

    except InvalidOperation:
        return await message.answer(
            "❌ Введите корректное число."
        )

    if amount <= 0:
        return await message.answer(
            "❌ Награда должна быть больше нуля."
        )

    await state.update_data(
        reward_amount=str(amount)
    )

    await message.answer(
        "<b>Выберите ограничение промокода</b>",
        parse_mode="HTML",
        reply_markup=limit_type_keyboard(),
    )


@router.callback_query(
    F.data == "promo:limit:activations"
)
async def promo_limit_activations(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.set_state(
        PromoCreateState.waiting_activation_limit
    )

    await callback.message.answer(
        "<b>Введите количество активаций</b>\n\n"
        "Например: <code>100</code>",
        parse_mode="HTML",
    )

    await callback.answer()


@router.message(
    PromoCreateState.waiting_activation_limit
)
async def promo_get_activation_limit(
    message: Message,
    state: FSMContext,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    value = (
        message.text
        or ""
    ).strip()

    if (
        not value.isdigit()
        or int(value) <= 0
    ):
        return await message.answer(
            "❌ Введите целое число больше нуля."
        )

    await state.update_data(
        max_activations=int(value),
        expires_at=None,
    )

    await state.set_state(
        PromoCreateState.waiting_subscription
    )

    await message.answer(
        "<b>Нужна обязательная подписка?</b>\n\n"
        "Для публичного канала отправьте:\n"
        "<code>@channel</code>\n\n"
        "Для приватного канала отправьте:\n"
        "<code>-1001234567890 https://t.me/+invite</code>",
        parse_mode="HTML",
        reply_markup=subscription_keyboard(),
    )


@router.callback_query(
    F.data == "promo:limit:time"
)
async def promo_limit_time(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.set_state(
        PromoCreateState.waiting_duration
    )

    await callback.message.answer(
        "<b>Введите срок действия</b>\n\n"
        "Примеры: <code>30m</code>, "
        "<code>1h</code>, <code>1d</code>",
        parse_mode="HTML",
    )

    await callback.answer()


@router.message(
    PromoCreateState.waiting_duration
)
async def promo_get_duration(
    message: Message,
    state: FSMContext,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    duration = parse_duration(
        message.text or ""
    )

    if duration is None:
        return await message.answer(
            "❌ Неверный срок. Используйте: "
            "30m, 1h, 1d."
        )

    await state.update_data(
        max_activations=None,
        expires_at=utcnow() + duration,
    )

    await state.set_state(
        PromoCreateState.waiting_subscription
    )

    await message.answer(
        "<b>Нужна обязательная подписка?</b>\n\n"
        "Для публичного канала отправьте:\n"
        "<code>@channel</code>\n\n"
        "Для приватного канала отправьте:\n"
        "<code>-1001234567890 https://t.me/+invite</code>",
        parse_mode="HTML",
        reply_markup=subscription_keyboard(),
    )


@router.callback_query(
    F.data == "promo:limit:none"
)
async def promo_limit_none(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.update_data(
        max_activations=None,
        expires_at=None,
    )

    await state.set_state(
        PromoCreateState.waiting_subscription
    )

    await callback.message.answer(
        "<b>Нужна обязательная подписка?</b>\n\n"
        "Для публичного канала отправьте:\n"
        "<code>@channel</code>\n\n"
        "Для приватного канала отправьте:\n"
        "<code>-1001234567890 https://t.me/+invite</code>",
        parse_mode="HTML",
        reply_markup=subscription_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data == "promo:subscription:none"
)
async def promo_without_subscription(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.update_data(
        required_chat_id=None,
        required_chat_title=None,
        required_chat_link=None,
    )

    await save_created_promo(
        callback.message,
        state,
    )

    await callback.answer()


@router.message(
    PromoCreateState.waiting_subscription
)
async def promo_get_subscription(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    if not owner_only(
        message.from_user.id
    ):
        return

    parts = (
        message.text
        or ""
    ).split()

    chat_id = None
    title = None
    link = None

    if len(parts) == 1:
        target = parts[0].strip()

        if target.startswith(
            "https://t.me/"
        ):
            target = (
                "@"
                + target.split(
                    "t.me/",
                    1,
                )[1]
                .split(
                    "?",
                    1,
                )[0]
            )

        if not target.startswith("@"):
            return await message.answer(
                "❌ Для приватного канала укажите "
                "ID и ссылку."
            )

        try:
            chat = await bot.get_chat(
                target
            )

        except Exception:
            return await message.answer(
                "❌ Бот не видит этот канал или чат."
            )

        chat_id = chat.id
        title = (
            chat.title
            or target
        )
        link = (
            f"https://t.me/"
            f"{target.lstrip('@')}"
        )

    elif len(parts) >= 2:
        try:
            chat_id = int(
                parts[0]
            )

        except ValueError:
            return await message.answer(
                "❌ Неверный ID."
            )

        link = parts[1]

        if not (
            link.startswith(
                "https://t.me/"
            )
            or link.startswith(
                "t.me/"
            )
        ):
            return await message.answer(
                "❌ Неверная Telegram-ссылка."
            )

        if link.startswith("t.me/"):
            link = (
                "https://"
                + link
            )

        try:
            chat = await bot.get_chat(
                chat_id
            )

        except Exception:
            return await message.answer(
                "❌ Бот не видит этот канал или чат."
            )

        title = (
            chat.title
            or str(chat_id)
        )

    else:
        return await message.answer(
            "❌ Неверный формат."
        )

    await state.update_data(
        required_chat_id=chat_id,
        required_chat_title=title,
        required_chat_link=link,
    )

    await save_created_promo(
        message,
        state,
    )


@router.callback_query(
    F.data == "promo:list"
)
async def promo_list(
    callback: CallbackQuery,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    async with async_session() as session:
        promos = (
            await session.execute(
                select(PromoCode)
                .order_by(
                    PromoCode.id.desc()
                )
                .limit(50)
            )
        ).scalars().all()

    lines = [
        "<b>📋 Промокоды</b>",
        "",
    ]

    for promo in promos:
        icon = (
            "⭐"
            if promo.reward_type == "stars"
            else "🪙"
        )

        status = (
            "активен"
            if promo.active
            else "отключён"
        )

        limit = (
            f"{promo.activations_count}/"
            f"{promo.max_activations}"
            if promo.max_activations is not None
            else str(
                promo.activations_count
            )
        )

        lines.extend([
            f"<code>#{escape(promo.code)}</code>",
            f"┣ Награда: <b>{format_amount(Decimal(promo.reward_amount))} {icon}</b>",
            f"┣ Активации: <b>{limit}</b>",
            f"┣ Срок: <b>{format_expiration(promo.expires_at)}</b>",
            f"┗ Статус: <b>{status}</b>",
            "",
        ])

    if not promos:
        lines.append(
            "Промокодов пока нет."
        )

    await safe_edit(
        callback,
        "\n".join(lines),
        promo_main_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data == "promo:delete_menu"
)
async def promo_delete_menu(
    callback: CallbackQuery,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    async with async_session() as session:
        promos = (
            await session.execute(
                select(PromoCode)
                .order_by(
                    PromoCode.id.desc()
                )
                .limit(50)
            )
        ).scalars().all()

    keyboard = []

    for promo in promos:
        keyboard.append([
            InlineKeyboardButton(
                text=f"🗑 #{promo.code}",
                callback_data=(
                    f"promo:delete:{promo.id}"
                ),
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="Назад",
            callback_data="promo:list",
        )
    ])

    await safe_edit(
        callback,
        "<b>Выберите промокод для удаления</b>",
        InlineKeyboardMarkup(
            inline_keyboard=keyboard
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("promo:delete:")
)
async def promo_delete(
    callback: CallbackQuery,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    try:
        promo_id = int(
            callback.data.rsplit(
                ":",
                1,
            )[1]
        )

    except ValueError:
        return await callback.answer(
            "Неверный ID.",
            show_alert=True,
        )

    async with async_session() as session:
        promo = await session.scalar(
            select(PromoCode)
            .where(
                PromoCode.id == promo_id
            )
            .with_for_update()
        )

        if promo is None:
            return await callback.answer(
                "Промокод не найден.",
                show_alert=True,
            )

        await session.delete(
            promo
        )

        await session.commit()

    await callback.answer(
        "Промокод удалён.",
        show_alert=True,
    )

    await promo_delete_menu(
        callback
    )


@router.callback_query(
    F.data == "promo:cancel"
)
async def promo_cancel(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not owner_only(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.clear()

    await safe_edit(
        callback,
        "<b>🎟 Управление промокодами</b>",
        promo_main_keyboard(),
    )

    await callback.answer()


# =========================================================
# PROMO ACTIVATION IN GROUPS
# =========================================================

@router.message(
    F.chat.type.in_({
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }),
    F.text.startswith("#"),
)
async def activate_promo_message(
    message: Message,
    bot: Bot,
):
    raw_code = (
        message.text
        or ""
    ).split(
        maxsplit=1
    )[0]

    code = normalize_code(
        raw_code
    )

    if not code:
        return

    async with async_session() as session:
        promo = await session.scalar(
            select(PromoCode).where(
                func.lower(
                    PromoCode.code
                )
                == code.lower()
            )
        )

    if promo is None:
        return

    success, result = await grant_promo(
        bot=bot,
        promo_id=promo.id,
        user_id=message.from_user.id,
    )

    if result == "SUBSCRIPTION_REQUIRED":
        return await show_subscription_required(
            message=message,
            promo=promo,
            user_id=message.from_user.id,
        )

    await message.reply(
        result,
        parse_mode="HTML",
    )


@router.callback_query(
    F.data.startswith("promo:claim:")
)
async def promo_claim_callback(
    callback: CallbackQuery,
    bot: Bot,
):
    try:
        _, _, promo_id_raw, user_id_raw = (
            callback.data.split(":")
        )

        promo_id = int(
            promo_id_raw
        )

        expected_user_id = int(
            user_id_raw
        )

    except (
        ValueError,
        IndexError,
    ):
        return await callback.answer(
            "Неверные данные.",
            show_alert=True,
        )

    if (
        callback.from_user.id
        != expected_user_id
    ):
        return await callback.answer(
            "Эта кнопка предназначена другому пользователю.",
            show_alert=True,
        )

    success, result = await grant_promo(
        bot=bot,
        promo_id=promo_id,
        user_id=callback.from_user.id,
    )

    if result == "SUBSCRIPTION_REQUIRED":
        return await callback.answer(
            "Сначала подпишитесь.",
            show_alert=True,
        )

    await safe_edit(
        callback,
        result,
        None,
    )

    await callback.answer()