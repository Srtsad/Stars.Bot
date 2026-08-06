from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation, ROUND_DOWN

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import User


router = Router()


# =========================
# НАСТРОЙКИ
# =========================

MIN_TOPUP_STARS = 1
MAX_TOPUP_STARS = 10_000

MIN_CUSTOM_COIN_STARS = 1
MAX_CUSTOM_COIN_STARS = 10_000

CUSTOM_COINS_PER_STAR = 1_700

PAYLOAD_TOPUP = "stars_topup"
PAYLOAD_COINS = "coins_purchase"


# Фиксированные пакеты Coins
COIN_PACKAGES = {
    50: 90_000,
    100: 180_000,
    250: 450_000,
    750: 1_400_000,
    1300: 2_800_000,
    2350: 4_500_000,
}


# =========================
# FSM
# =========================

class TopUpState(StatesGroup):
    waiting_stars_topup_amount = State()

    waiting_ad_convert_amount = State()

    waiting_coin_invoice_amount = State()

    waiting_coin_balance_amount = State()


# =========================
# HELPERS
# =========================

def to_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0.00")

    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0.00")


def fmt(value) -> str:
    number = to_decimal(value).quantize(
        Decimal("0.01"),
        rounding=ROUND_DOWN
    )

    text = format(number, "f")

    if "." in text:
        text = text.rstrip("0").rstrip(".")

    return text or "0"


def fmt_int(value: int | Decimal) -> str:
    try:
        number = int(value)
    except Exception:
        number = 0

    return f"{number:,}".replace(",", ".")


def create_payment_id() -> str:
    return uuid.uuid4().hex[:12].upper()


async def get_user(
    session,
    telegram_id: int,
) -> User | None:
    result = await session.execute(
        select(User).where(
            User.telegram_id == telegram_id
        )
    )

    return result.scalar_one_or_none()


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


def parse_positive_decimal(text: str) -> Decimal | None:
    try:
        value = Decimal(
            text.strip()
            .replace(",", ".")
            .replace(" ", "")
        )
    except (InvalidOperation, AttributeError):
        return None

    if value <= 0:
        return None

    return value.quantize(
        Decimal("0.01"),
        rounding=ROUND_DOWN
    )


def cancel_keyboard(
    back_callback: str,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=back_callback
                )
            ]
        ]
    )


# =========================
# ГЛАВНОЕ МЕНЮ
# =========================

def topup_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⭐ Пополнить Stars",
                    callback_data="topup_stars"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Конвертация",
                    callback_data="topup_convert"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="cabinet"
                )
            ]
        ]
    )


@router.callback_query(F.data == "topup_balance")
async def topup_menu(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)
    ad_balance = to_decimal(user.ad_balance)
    coin_balance = to_decimal(
        getattr(user, "coin_balance", 0)
    )

    text = (
        "<b>Пополнение баланса</b>\n\n"
        f"Доступный баланс: <b>{fmt(balance)} ⭐</b>\n"
        f"Рекламный баланс: <b>{fmt(ad_balance)} ⭐</b>\n"
        f"Coins-баланс: <b>{fmt_int(coin_balance)} Coins</b>\n\n"

        "<b>Пополнить Stars</b>\n"
        "Оплата через Telegram Stars. После успешной оплаты "
        "Stars поступят на доступный баланс.\n\n"

        "<b>Конвертация</b>\n"
        "Доступные Stars можно перевести на рекламный баланс "
        "или обменять на Coins."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=topup_menu_keyboard()
    )

    await callback.answer()


# =========================
# ПОПОЛНЕНИЕ STARS
# =========================

@router.callback_query(F.data == "topup_stars")
async def topup_stars(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()
    await state.set_state(
        TopUpState.waiting_stars_topup_amount
    )

    text = (
        "<b>Пополнение Stars-баланса</b>\n\n"
        f"Введите количество Telegram Stars от "
        f"<b>{MIN_TOPUP_STARS}</b> до "
        f"<b>{fmt_int(MAX_TOPUP_STARS)}</b>.\n\n"
        "После оплаты Stars поступят на ваш доступный баланс."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=cancel_keyboard(
            "topup_balance"
        )
    )

    await callback.answer()


@router.message(
    TopUpState.waiting_stars_topup_amount
)
async def receive_stars_topup_amount(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    try:
        amount = int(
            message.text.strip()
            .replace(" ", "")
        )
    except (ValueError, AttributeError):
        return await message.answer(
            "Введите целое число Stars."
        )

    if not (
        MIN_TOPUP_STARS
        <= amount
        <= MAX_TOPUP_STARS
    ):
        return await message.answer(
            f"Введите сумму от {MIN_TOPUP_STARS} до "
            f"{fmt_int(MAX_TOPUP_STARS)} Stars."
        )

    await state.clear()

    payment_id = create_payment_id()

    payload = (
        f"{PAYLOAD_TOPUP}:"
        f"{message.from_user.id}:"
        f"{amount}:"
        f"{payment_id}"
    )

    invoice_link = await bot.create_invoice_link(
        title="Пополнение Stars-баланса",
        description=(
            f"Пополнение доступного баланса "
            f"на {amount} Telegram Stars"
        ),
        payload=payload,
        currency="XTR",
        prices=[
            LabeledPrice(
                label=f"{amount} Telegram Stars",
                amount=amount
            )
        ]
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"⭐ Оплатить {amount} Stars",
                    url=invoice_link
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="topup_balance"
                )
            ]
        ]
    )

    await message.answer(
        "<b>Счёт создан</b>\n\n"
        f"Пополнение баланса: <b>{amount} ⭐</b>\n"
        f"ID платежа: <code>{payment_id}</code>\n\n"
        f"Пожалуйста, оплатите "
        f"<b>{amount} Telegram Stars</b> "
        f"по кнопке ниже.",
        reply_markup=keyboard
    )


# =========================
# МЕНЮ КОНВЕРТАЦИИ
# =========================

def conversion_menu_keyboard(
    has_balance: bool,
) -> InlineKeyboardMarkup:
    keyboard = []

    if has_balance:
        keyboard.extend([
            [
                InlineKeyboardButton(
                    text="⭐ → Рекламный баланс",
                    callback_data="convert_stars_to_ad"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⭐ → Coins с баланса",
                    callback_data="convert_stars_to_coins"
                )
            ]
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="💳 Купить Coins за Telegram Stars",
            callback_data="buy_coins_invoice"
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="topup_balance"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


@router.callback_query(F.data == "topup_convert")
async def topup_convert(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)
    ad_balance = to_decimal(user.ad_balance)
    coin_balance = to_decimal(
        getattr(user, "coin_balance", 0)
    )

    custom_coins = int(
        balance * CUSTOM_COINS_PER_STAR
    )

    text = (
        "<b>Конвертация</b>\n\n"
        f"Доступно Stars: <b>{fmt(balance)} ⭐</b>\n"
        f"Рекламный баланс: <b>{fmt(ad_balance)} ⭐</b>\n"
        f"Coins-баланс: <b>{fmt_int(coin_balance)} Coins</b>\n\n"

        "<b>Stars → рекламный баланс</b>\n"
        "Курс: <b>1 ⭐ = 1 ⭐ рекламного баланса</b>.\n\n"

        "<b>Stars → Coins</b>\n"
        f"Обычный курс: "
        f"<b>1 ⭐ = {fmt_int(CUSTOM_COINS_PER_STAR)} Coins</b>.\n"
        f"За весь доступный баланс можно получить: "
        f"<b>{fmt_int(custom_coins)} Coins</b>.\n\n"

        "Также доступны специальные пакеты Coins "
        "с более выгодным курсом."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=conversion_menu_keyboard(
            has_balance=balance > 0
        )
    )

    await callback.answer()


# =========================
# STARS → РЕКЛАМНЫЙ БАЛАНС
# =========================

@router.callback_query(
    F.data == "convert_stars_to_ad"
)
async def convert_stars_to_ad(
    callback: CallbackQuery,
    state: FSMContext,
):
    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)

    if balance <= 0:
        return await callback.answer(
            "У вас нет Stars для конвертации.",
            show_alert=True
        )

    await state.clear()
    await state.set_state(
        TopUpState.waiting_ad_convert_amount
    )

    text = (
        "<b>Stars → рекламный баланс</b>\n\n"
        f"Доступно: <b>{fmt(balance)} ⭐</b>\n"
        "Курс: <b>1 ⭐ = 1 ⭐ рекламного баланса</b>.\n\n"
        "Введите количество Stars для конвертации."
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"Перевести все {fmt(balance)} ⭐",
                    callback_data="convert_all_stars_to_ad"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="topup_convert"
                )
            ]
        ]
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=keyboard
    )

    await callback.answer()


@router.message(
    TopUpState.waiting_ad_convert_amount
)
async def receive_ad_convert_amount(
    message: Message,
    state: FSMContext,
):
    amount = parse_positive_decimal(
        message.text
    )

    if amount is None:
        return await message.answer(
            "Введите корректное положительное число."
        )

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=message.from_user.id,
        )

        if user is None:
            await state.clear()

            return await message.answer(
                "Пользователь не найден."
            )

        balance = to_decimal(user.balance)

        if amount > balance:
            return await message.answer(
                f"Недостаточно Stars.\n"
                f"Доступно: {fmt(balance)} ⭐"
            )

        user.balance = balance - amount
        user.ad_balance = (
            to_decimal(user.ad_balance) + amount
        )

        await session.commit()

    await state.clear()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Конвертация",
                    callback_data="topup_convert"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 В кабинет",
                    callback_data="cabinet"
                )
            ]
        ]
    )

    await message.answer(
        "<b>Конвертация выполнена</b>\n\n"
        f"Списано с доступного баланса: "
        f"<b>{fmt(amount)} ⭐</b>\n"
        f"Добавлено на рекламный баланс: "
        f"<b>{fmt(amount)} ⭐</b>",
        reply_markup=keyboard
    )


@router.callback_query(
    F.data == "convert_all_stars_to_ad"
)
async def convert_all_stars_to_ad(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        balance = to_decimal(user.balance)

        if balance <= 0:
            return await callback.answer(
                "У вас нет Stars для конвертации.",
                show_alert=True
            )

        user.balance = Decimal("0.00")
        user.ad_balance = (
            to_decimal(user.ad_balance) + balance
        )

        await session.commit()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Конвертация",
                    callback_data="topup_convert"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 В кабинет",
                    callback_data="cabinet"
                )
            ]
        ]
    )

    await safe_edit(
        callback=callback,
        text=(
            "<b>Конвертация выполнена</b>\n\n"
            f"На рекламный баланс переведено: "
            f"<b>{fmt(balance)} ⭐</b>"
        ),
        reply_markup=keyboard
    )

    await callback.answer(
        "Баланс успешно конвертирован."
    )


# =========================
# ПАКЕТЫ COINS
# =========================

def coin_packages_keyboard(
    payment_type: str,
) -> InlineKeyboardMarkup:
    """
    payment_type:
    invoice — оплата реальными Telegram Stars;
    balance — списание с доступного баланса.
    """

    prefix = (
        "coin_invoice_package"
        if payment_type == "invoice"
        else "coin_balance_package"
    )

    custom_callback = (
        "coin_invoice_custom"
        if payment_type == "invoice"
        else "coin_balance_custom"
    )

    back_callback = (
        "buy_coins_invoice"
        if payment_type == "invoice"
        else "convert_stars_to_coins"
    )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="90.000 Coins — 50 ⭐",
                    callback_data=f"{prefix}:50"
                ),
                InlineKeyboardButton(
                    text="180.000 Coins — 100 ⭐",
                    callback_data=f"{prefix}:100"
                )
            ],
            [
                InlineKeyboardButton(
                    text="450.000 Coins — 250 ⭐",
                    callback_data=f"{prefix}:250"
                )
            ],
            [
                InlineKeyboardButton(
                    text="1.400.000 Coins — 750 ⭐",
                    callback_data=f"{prefix}:750"
                )
            ],
            [
                InlineKeyboardButton(
                    text="2.800.000 Coins — 1.300 ⭐",
                    callback_data=f"{prefix}:1300"
                )
            ],
            [
                InlineKeyboardButton(
                    text="4.500.000 Coins — 2.350 ⭐",
                    callback_data=f"{prefix}:2350"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✏️ Другая сумма",
                    callback_data=custom_callback
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data=back_callback
                )
            ]
        ]
    )


# =========================
# ПОКУПКА COINS ЧЕРЕЗ ИНВОЙС
# =========================

@router.callback_query(
    F.data == "buy_coins_invoice"
)
async def buy_coins_invoice(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    text = (
        "<b>Покупка Coins</b>\n\n"
        "Выберите готовый пакет Coins.\n\n"
        "Оплата производится напрямую через "
        "<b>Telegram Stars</b>.\n"
        "После успешной оплаты Coins автоматически "
        "поступят на ваш баланс.\n\n"
        f"Для другой суммы действует курс:\n"
        f"<b>1 ⭐ = {fmt_int(CUSTOM_COINS_PER_STAR)} Coins</b>."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=coin_packages_keyboard(
            payment_type="invoice"
        )
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("coin_invoice_package:")
)
async def select_invoice_coin_package(
    callback: CallbackQuery,
    bot: Bot,
):
    try:
        stars = int(
            callback.data.split(":")[1]
        )
    except (ValueError, IndexError):
        return await callback.answer(
            "Ошибка выбранного пакета.",
            show_alert=True
        )

    coins = COIN_PACKAGES.get(stars)

    if coins is None:
        return await callback.answer(
            "Пакет не найден.",
            show_alert=True
        )

    await send_coin_invoice(
        bot=bot,
        chat_id=callback.from_user.id,
        user_id=callback.from_user.id,
        stars=stars,
        coins=coins,
    )

    await callback.answer()


@router.callback_query(
    F.data == "coin_invoice_custom"
)
async def custom_invoice_coin_amount(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()
    await state.set_state(
        TopUpState.waiting_coin_invoice_amount
    )

    text = (
        "<b>Другая сумма Coins</b>\n\n"
        "Укажите количество Telegram Stars, "
        "которое хотите потратить.\n\n"
        f"Курс: "
        f"<b>1 ⭐ = {fmt_int(CUSTOM_COINS_PER_STAR)} Coins</b>\n"
        f"Минимум: <b>{MIN_CUSTOM_COIN_STARS} ⭐</b>\n"
        f"Максимум: "
        f"<b>{fmt_int(MAX_CUSTOM_COIN_STARS)} ⭐</b>"
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=cancel_keyboard(
            "buy_coins_invoice"
        )
    )

    await callback.answer()


@router.message(
    TopUpState.waiting_coin_invoice_amount
)
async def receive_custom_invoice_amount(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    try:
        stars = int(
            message.text.strip()
            .replace(" ", "")
        )
    except (ValueError, AttributeError):
        return await message.answer(
            "Введите целое количество Stars."
        )

    if not (
        MIN_CUSTOM_COIN_STARS
        <= stars
        <= MAX_CUSTOM_COIN_STARS
    ):
        return await message.answer(
            f"Введите сумму от "
            f"{MIN_CUSTOM_COIN_STARS} до "
            f"{fmt_int(MAX_CUSTOM_COIN_STARS)} Stars."
        )

    coins = stars * CUSTOM_COINS_PER_STAR

    await state.clear()

    await send_coin_invoice(
        bot=bot,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        stars=stars,
        coins=coins,
    )


async def send_coin_invoice(
    bot: Bot,
    chat_id: int,
    user_id: int,
    stars: int,
    coins: int,
):
    payment_id = create_payment_id()

    payload = (
        f"{PAYLOAD_COINS}:"
        f"{user_id}:"
        f"{stars}:"
        f"{coins}:"
        f"{payment_id}"
    )

    invoice_link = await bot.create_invoice_link(
        title=f"{fmt_int(coins)} Coins",
        description=(
            f"Покупка {fmt_int(coins)} Coins "
            f"за {stars} Telegram Stars"
        ),
        payload=payload,
        currency="XTR",
        prices=[
            LabeledPrice(
                label=f"{fmt_int(coins)} Coins",
                amount=stars
            )
        ]
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"⭐ Оплатить {fmt_int(stars)} Stars",
                    url=invoice_link
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ К пакетам",
                    callback_data="buy_coins_invoice"
                )
            ]
        ]
    )

    await bot.send_message(
        chat_id=chat_id,
        text=(
            "<b>Счёт создан</b>\n\n"
            f"Пополнение на: "
            f"<b>{fmt_int(coins)} Coins</b>\n"
            f"ID платежа: "
            f"<code>{payment_id}</code>\n\n"
            f"Пожалуйста, оплатите "
            f"<b>{fmt_int(stars)} Telegram Stars</b> "
            f"по кнопке ниже."
        ),
        reply_markup=keyboard,
        parse_mode="HTML"
    )


# =========================
# ПОКУПКА COINS С БАЛАНСА
# =========================

@router.callback_query(
    F.data == "convert_stars_to_coins"
)
async def convert_stars_to_coins(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)
    whole_stars = int(balance)

    text = (
        "<b>Stars → Coins</b>\n\n"
        f"Доступный баланс: <b>{fmt(balance)} ⭐</b>\n"
        f"Для обмена доступно целых Stars: "
        f"<b>{fmt_int(whole_stars)} ⭐</b>\n\n"
        "Выберите пакет. Его стоимость будет списана "
        "с доступного Stars-баланса.\n\n"
        f"Для другой суммы действует курс:\n"
        f"<b>1 ⭐ = {fmt_int(CUSTOM_COINS_PER_STAR)} Coins</b>."
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=coin_packages_keyboard(
            payment_type="balance"
        )
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("coin_balance_package:")
)
async def select_balance_coin_package(
    callback: CallbackQuery,
):
    try:
        stars = int(
            callback.data.split(":")[1]
        )
    except (ValueError, IndexError):
        return await callback.answer(
            "Ошибка выбранного пакета.",
            show_alert=True
        )

    coins = COIN_PACKAGES.get(stars)

    if coins is None:
        return await callback.answer(
            "Пакет не найден.",
            show_alert=True
        )

    await confirm_coin_balance_purchase(
        callback=callback,
        stars=stars,
        coins=coins,
    )


@router.callback_query(
    F.data == "coin_balance_custom"
)
async def custom_balance_coin_amount(
    callback: CallbackQuery,
    state: FSMContext,
):
    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)

    if balance < 1:
        return await callback.answer(
            "На доступном балансе недостаточно Stars.",
            show_alert=True
        )

    await state.clear()
    await state.set_state(
        TopUpState.waiting_coin_balance_amount
    )

    text = (
        "<b>Другая сумма Coins</b>\n\n"
        f"Доступно: <b>{fmt(balance)} ⭐</b>\n"
        f"Курс: "
        f"<b>1 ⭐ = {fmt_int(CUSTOM_COINS_PER_STAR)} Coins</b>\n\n"
        "Введите целое количество Stars, "
        "которое нужно списать с доступного баланса.\n\n"
        f"Максимум за одну операцию: "
        f"<b>{fmt_int(MAX_CUSTOM_COIN_STARS)} ⭐</b>"
    )

    await safe_edit(
        callback=callback,
        text=text,
        reply_markup=cancel_keyboard(
            "convert_stars_to_coins"
        )
    )

    await callback.answer()


@router.message(
    TopUpState.waiting_coin_balance_amount
)
async def receive_custom_balance_amount(
    message: Message,
    state: FSMContext,
):
    try:
        stars = int(
            message.text.strip()
            .replace(" ", "")
        )
    except (ValueError, AttributeError):
        return await message.answer(
            "Введите целое количество Stars."
        )

    if not (
        MIN_CUSTOM_COIN_STARS
        <= stars
        <= MAX_CUSTOM_COIN_STARS
    ):
        return await message.answer(
            f"Введите сумму от "
            f"{MIN_CUSTOM_COIN_STARS} до "
            f"{fmt_int(MAX_CUSTOM_COIN_STARS)} Stars."
        )

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=message.from_user.id,
        )

    if user is None:
        await state.clear()

        return await message.answer(
            "Пользователь не найден."
        )

    balance = to_decimal(user.balance)

    if balance < Decimal(stars):
        return await message.answer(
            f"Недостаточно Stars.\n"
            f"Доступно: {fmt(balance)} ⭐"
        )

    await state.clear()

    coins = stars * CUSTOM_COINS_PER_STAR

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=(
                        f"confirm_coin_balance:"
                        f"{stars}:{coins}"
                    )
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="convert_stars_to_coins"
                )
            ]
        ]
    )

    await message.answer(
        "<b>Подтверждение конвертации</b>\n\n"
        f"Будет списано: <b>{fmt_int(stars)} ⭐</b>\n"
        f"Будет начислено: "
        f"<b>{fmt_int(coins)} Coins</b>\n\n"
        "Подтвердите операцию.",
        reply_markup=keyboard
    )


async def confirm_coin_balance_purchase(
    callback: CallbackQuery,
    stars: int,
    coins: int,
):
    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    balance = to_decimal(user.balance)

    if balance < Decimal(stars):
        return await callback.answer(
            f"Недостаточно Stars. "
            f"Доступно: {fmt(balance)} ⭐",
            show_alert=True
        )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=(
                        f"confirm_coin_balance:"
                        f"{stars}:{coins}"
                    )
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="convert_stars_to_coins"
                )
            ]
        ]
    )

    await safe_edit(
        callback=callback,
        text=(
            "<b>Подтверждение конвертации</b>\n\n"
            f"Будет списано: "
            f"<b>{fmt_int(stars)} ⭐</b>\n"
            f"Будет начислено: "
            f"<b>{fmt_int(coins)} Coins</b>\n\n"
            "Подтвердите операцию."
        ),
        reply_markup=keyboard
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("confirm_coin_balance:")
)
async def execute_coin_balance_purchase(
    callback: CallbackQuery,
):
    parts = callback.data.split(":")

    if len(parts) != 3:
        return await callback.answer(
            "Ошибка операции.",
            show_alert=True
        )

    try:
        stars = int(parts[1])
        coins = int(parts[2])
    except ValueError:
        return await callback.answer(
            "Ошибка суммы.",
            show_alert=True
        )

    valid_package = (
        COIN_PACKAGES.get(stars) == coins
    )

    valid_custom = (
        coins == stars * CUSTOM_COINS_PER_STAR
        and MIN_CUSTOM_COIN_STARS
        <= stars
        <= MAX_CUSTOM_COIN_STARS
    )

    if not valid_package and not valid_custom:
        return await callback.answer(
            "Некорректный курс обмена.",
            show_alert=True
        )

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=callback.from_user.id,
        )

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        balance = to_decimal(user.balance)

        if balance < Decimal(stars):
            return await callback.answer(
                f"Недостаточно Stars. "
                f"Доступно: {fmt(balance)} ⭐",
                show_alert=True
            )

        user.balance = (
            balance - Decimal(stars)
        )

        user.coin_balance = (
            to_decimal(
                getattr(user, "coin_balance", 0)
            )
            + Decimal(coins)
        )

        await session.commit()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🪙 Купить ещё Coins",
                    callback_data="convert_stars_to_coins"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 В кабинет",
                    callback_data="cabinet"
                )
            ]
        ]
    )

    await safe_edit(
        callback=callback,
        text=(
            "<b>Конвертация выполнена</b>\n\n"
            f"Списано: <b>{fmt_int(stars)} ⭐</b>\n"
            f"Начислено: "
            f"<b>{fmt_int(coins)} Coins</b>"
        ),
        reply_markup=keyboard
    )

    await callback.answer(
        "Coins успешно начислены."
    )


# =========================
# PRE-CHECKOUT
# =========================

@router.pre_checkout_query()
async def pre_checkout(
    query: PreCheckoutQuery,
):
    payload = query.invoice_payload or ""

    if not (
        payload.startswith(f"{PAYLOAD_TOPUP}:")
        or payload.startswith(f"{PAYLOAD_COINS}:")
    ):
        return

    await query.answer(ok=True)


# =========================
# УСПЕШНАЯ ОПЛАТА
# =========================

@router.message(F.successful_payment)
async def successful_payment(
    message: Message,
):
    payment = message.successful_payment
    payload = payment.invoice_payload or ""

    if payload.startswith(f"{PAYLOAD_TOPUP}:"):
        await process_stars_topup_payment(
            message=message,
            payload=payload,
        )
        return

    if payload.startswith(f"{PAYLOAD_COINS}:"):
        await process_coin_payment(
            message=message,
            payload=payload,
        )
        return


async def process_stars_topup_payment(
    message: Message,
    payload: str,
):
    parts = payload.split(":")

    if len(parts) != 4:
        return

    try:
        payload_user_id = int(parts[1])
        amount = int(parts[2])
        payment_id = parts[3]
    except ValueError:
        return

    if payload_user_id != message.from_user.id:
        return

    paid_amount = int(
        message.successful_payment.total_amount
    )

    if paid_amount != amount:
        return

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=message.from_user.id,
        )

        if user is None:
            return await message.answer(
                "Оплата получена, но пользователь "
                "не найден. Обратитесь к администратору."
            )

        user.balance = (
            to_decimal(user.balance)
            + Decimal(amount)
        )

        await session.commit()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Конвертация",
                    callback_data="topup_convert"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 В кабинет",
                    callback_data="cabinet"
                )
            ]
        ]
    )

    await message.answer(
        "<b>Оплата прошла успешно</b>\n\n"
        f"На доступный баланс добавлено: "
        f"<b>{fmt_int(amount)} ⭐</b>\n"
        f"ID платежа: <code>{payment_id}</code>\n\n"
        "Теперь Stars можно использовать или "
        "перевести на рекламный баланс и Coins.",
        reply_markup=keyboard
    )


async def process_coin_payment(
    message: Message,
    payload: str,
):
    parts = payload.split(":")

    if len(parts) != 5:
        return

    try:
        payload_user_id = int(parts[1])
        stars = int(parts[2])
        coins = int(parts[3])
        payment_id = parts[4]
    except ValueError:
        return

    if payload_user_id != message.from_user.id:
        return

    paid_amount = int(
        message.successful_payment.total_amount
    )

    if paid_amount != stars:
        return

    valid_package = (
        COIN_PACKAGES.get(stars) == coins
    )

    valid_custom = (
        coins == stars * CUSTOM_COINS_PER_STAR
        and MIN_CUSTOM_COIN_STARS
        <= stars
        <= MAX_CUSTOM_COIN_STARS
    )

    if not valid_package and not valid_custom:
        return

    async with async_session() as session:
        user = await get_user(
            session=session,
            telegram_id=message.from_user.id,
        )

        if user is None:
            return await message.answer(
                "Оплата получена, но пользователь "
                "не найден. Обратитесь к администратору."
            )

        user.coin_balance = (
            to_decimal(
                getattr(user, "coin_balance", 0)
            )
            + Decimal(coins)
        )

        await session.commit()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🪙 Купить ещё Coins",
                    callback_data="buy_coins_invoice"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 В кабинет",
                    callback_data="cabinet"
                )
            ]
        ]
    )

    await message.answer(
        "<b>Оплата прошла успешно</b>\n\n"
        f"Оплачено: <b>{fmt_int(stars)} ⭐</b>\n"
        f"Начислено: "
        f"<b>{fmt_int(coins)} Coins</b>\n"
        f"ID платежа: <code>{payment_id}</code>",
        reply_markup=keyboard
    )