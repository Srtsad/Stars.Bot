from decimal import Decimal

from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    PreCheckoutQuery,
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State

from sqlalchemy import select

from app.database.db import async_session
from app.database.models import User
from app.utils import emoji

router = Router()


class TopUpState(StatesGroup):
    amount = State()


def fmt(value):
    if value is None:
        return "0"

    value = Decimal(str(value))

    if value == value.to_integral():
        return str(int(value))

    return str(value.normalize())


def topup_menu_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Stars",
                    callback_data="topup_stars"
                ),
                InlineKeyboardButton(
                    text="Конвертация",
                    callback_data="topup_convert"
                )
            ]
        ]
    )


@router.callback_query(F.data == "topup_balance")
async def topup_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        "Пополнение рекламного баланса\n\n"
        "Stars — пополнить через оплату Telegram Stars.\n"
        "Конвертация — перевести доступный баланс в рекламный.",
        reply_markup=topup_menu_kb()
    )

    await callback.answer()


@router.callback_query(F.data == "topup_stars")
async def topup_stars(callback: CallbackQuery, state: FSMContext):
    await state.set_state(TopUpState.amount)

    await callback.message.answer(
        "Введите сумму от 1 до 1000:"
    )

    await callback.answer()


@router.message(TopUpState.amount)
async def get_topup_amount(message: Message, state: FSMContext):
    try:
        amount = int(message.text)

        if amount < 1 or amount > 1000:
            raise ValueError

    except Exception:
        return await message.answer(
            "Введите число от 1 до 1000."
        )

    await state.clear()

    await message.answer_invoice(
        title="Рекламный баланс",
        description=f"Пополнение рекламного баланса на {amount}{emoji.s9}",
        payload=f"ad_balance_{amount}",
        currency="XTR",
        prices=[
            LabeledPrice(
                label="Telegram Stars",
                amount=amount
            )
        ]
    )


@router.callback_query(F.data == "topup_convert")
async def topup_convert(callback: CallbackQuery):
    async with async_session() as session:
        result = await session.execute(
            select(User).where(
                User.telegram_id == callback.from_user.id
            )
        )

        user = result.scalar_one_or_none()

        if user is None:
            return await callback.answer(
                "Пользователь не найден.",
                show_alert=True
            )

        balance = Decimal(str(user.balance or 0))

        if balance <= 0:
            return await callback.answer(
                "У вас нет доступного баланса для конвертации.",
                show_alert=True
            )

        user.balance = Decimal("0.00")
        user.ad_balance = Decimal(str(user.ad_balance or 0)) + balance

        await session.commit()

    await callback.message.answer(
        "Конвертация выполнена.\n\n"
        f"Переведено в рекламный баланс: {fmt(balance)}{emoji.s9}"
    )

    await callback.answer()


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload

    if not payload.startswith("ad_balance_"):
        return

    amount = Decimal(payload.replace("ad_balance_", ""))

    async with async_session() as session:
        result = await session.execute(
            select(User).where(
                User.telegram_id == message.from_user.id
            )
        )

        user = result.scalar_one_or_none()

        if user:
            user.ad_balance = Decimal(str(user.ad_balance or 0)) + amount
            await session.commit()

    await message.answer(
        "Оплата прошла успешно.\n\n"
        f"На рекламный баланс добавлено: {fmt(amount)}{emoji.s9}"
    )