from datetime import datetime, timezone, timedelta
from decimal import Decimal

import asyncio

from aiogram import Router, F, Bot
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from sqlalchemy import select, func, update, delete

from app.config import ADMINS
from app.database.db import async_session
from app.database.models import User, TaskCompletion, WithdrawRequest


router = Router()

WITHDRAW_ACCOUNT = "@sseeger"
WITHDRAW_AMOUNTS = [15, 25, 50, 100]


class WithdrawFSM(StatesGroup):
    waiting_username = State()


def now_utc():
    return datetime.now(timezone.utc)


def fmt(value):
    if value is None:
        return "0"

    value = Decimal(str(value))

    if value == value.to_integral():
        return str(int(value))

    return str(value.normalize())


def withdraw_amounts_kb():
    keyboard = [
        [
            InlineKeyboardButton(text="15⭐", callback_data="withdraw_amount:15"),
            InlineKeyboardButton(text="25⭐", callback_data="withdraw_amount:25"),
        ],
        [
            InlineKeyboardButton(text="50⭐", callback_data="withdraw_amount:50"),
            InlineKeyboardButton(text="100⭐", callback_data="withdraw_amount:100"),
        ],
    ]

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def check_data_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Всё верно", callback_data="withdraw_confirm"),
                InlineKeyboardButton(text="❌ Отмена", callback_data="withdraw_cancel"),
            ]
        ]
    )


def sent_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Отправлено", callback_data="withdraw_sent")
            ]
        ]
    )


def admin_request_kb(request_id: int):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Принять",
                    callback_data=f"admin_withdraw_accept:{request_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=f"admin_withdraw_cancel:{request_id}"
                ),
            ]
        ]
    )


async def get_completed_count(session, user_id: int):
    count = await session.scalar(
        select(func.count(TaskCompletion.id)).where(
            TaskCompletion.user_id == user_id,
            TaskCompletion.status.in_(["frozen", "warning", "unlocked", "approved"])
        )
    )

    return count or 0


async def get_pending_withdraw_count(session):
    count = await session.scalar(
        select(func.count(WithdrawRequest.id)).where(
            WithdrawRequest.status == "pending"
        )
    )

    return count or 0


@router.message(F.text == "Вывести звёзды")
async def withdraw_start(message: Message, state: FSMContext):
    await state.clear()

    user_id = message.from_user.id

    async with async_session() as session:
        user = await session.scalar(
            select(User).where(User.telegram_id == user_id)
        )

        if user is None:
            return await message.answer("Пользователь не найден.")

        balance = Decimal(str(user.balance or 0))

    await message.answer(
        f"Заработано: <b>{fmt(balance)}</b>⭐️\n\n"
        "🔻 Выбери, подарок за сколько звёзд хочешь получить:",
        parse_mode="HTML",
        reply_markup=withdraw_amounts_kb()
    )


@router.callback_query(F.data.startswith("withdraw_amount:"))
async def withdraw_choose_amount(callback: CallbackQuery, state: FSMContext):
    amount = Decimal(callback.data.split(":")[1])
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await session.scalar(
            select(User).where(User.telegram_id == user_id)
        )

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))

        if balance < amount:
            return await callback.answer(
                f"Недостаточно звёзд. У вас {fmt(balance)}⭐",
                show_alert=True
            )

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawFSM.waiting_username)

    await callback.message.answer(
        "📃 Отправьте юзернейм, куда хотите отправить подарок\n\n"
        "Пример: @vlttem"
    )

    await callback.answer()


@router.message(WithdrawFSM.waiting_username)
async def withdraw_get_username(message: Message, state: FSMContext):
    username = (message.text or "").strip()

    if not username.startswith("@") or len(username) < 2:
        return await message.answer(
            "Отправьте юзернейм в формате @username"
        )

    await state.update_data(target_username=username)

    await message.answer(
        f"❓ Проверьте данные: <b>{username}</b>",
        parse_mode="HTML",
        reply_markup=check_data_kb()
    )


@router.callback_query(F.data == "withdraw_cancel")
async def withdraw_cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.answer("❌ Вывод отменён.")
    await callback.answer()


@router.callback_query(F.data == "withdraw_confirm")
async def withdraw_confirm(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()

    target_username = data.get("target_username")

    if not target_username:
        await state.clear()
        return await callback.message.answer("Ошибка данных. Начните вывод заново.")

    await callback.message.answer(
        f"🌟 Для вывода звезд {target_username} должен отправить нашему аккаунту "
        f"для вывода {WITHDRAW_ACCOUNT} любое сообщение\n\n"
        'После отправки нажмите на кнопку "Отправлено"',
        reply_markup=sent_kb()
    )

    await callback.answer()


@router.callback_query(F.data == "withdraw_sent")
async def withdraw_sent(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()

    amount = Decimal(str(data.get("amount", "0")))
    target_username = data.get("target_username")
    user_id = callback.from_user.id

    if amount <= 0 or not target_username:
        await state.clear()
        return await callback.message.answer("Ошибка данных. Начните вывод заново.")

    async with async_session() as session:
        user = await session.scalar(
            select(User).where(User.telegram_id == user_id)
        )

        if user is None:
            await state.clear()
            return await callback.message.answer("Пользователь не найден.")

        balance = Decimal(str(user.balance or 0))

        if balance < amount:
            await state.clear()
            return await callback.message.answer(
                f"Недостаточно звёзд. У вас {fmt(balance)}⭐"
            )

        request = WithdrawRequest(
            user_id=user_id,
            target_username=target_username,
            amount=amount,
            status="pending"
        )

        session.add(request)
        await session.commit()

    await state.clear()

    await callback.message.answer("✅ Заявка на вывод успешно отправлена!")

    async with async_session() as session:
        pending_count = await get_pending_withdraw_count(session)

    for admin_id in ADMINS:
        try:
            await callback.bot.send_message(
                admin_id,
                f"Новая заявка на вывод.\nВсего заявок: {pending_count}"
            )
        except Exception:
            pass

    await callback.answer()


@router.message(F.text == "/zaivki")
async def admin_withdraw_requests(message: Message):
    if message.from_user.id not in ADMINS:
        return await message.answer("Нет доступа.")

    async with async_session() as session:
        requests = (
            await session.execute(
                select(WithdrawRequest)
                .where(WithdrawRequest.status == "pending")
                .order_by(WithdrawRequest.created_at.asc())
            )
        ).scalars().all()

        total = len(requests)

        if total == 0:
            return await message.answer("Заявок на вывод: 0/0")

        for index, req in enumerate(requests, start=1):
            user = await session.scalar(
                select(User).where(User.telegram_id == req.user_id)
            )

            completed_count = await get_completed_count(session, req.user_id)

            if user:
                username = f"@{user.username}" if user.username else "Без username"
                full_name = user.full_name
                balance = Decimal(str(user.balance or 0))
                ad_balance = Decimal(str(user.ad_balance or 0))
                pending = Decimal(str(user.pending_withdraw or 0))
                total_withdrawn = Decimal(str(user.total_withdrawn or 0))
            else:
                username = "Пользователь не найден"
                full_name = "Неизвестно"
                balance = Decimal("0")
                ad_balance = Decimal("0")
                pending = Decimal("0")
                total_withdrawn = Decimal("0")

            total_balance = balance + ad_balance + pending

            text = (
                f"<b>Заявка на вывод {index}/{total}</b>\n\n"
                f"<b>Кто создал:</b> <code>{req.user_id}</code>\n"
                f"<b>Username:</b> {username}\n"
                f"<b>Имя:</b> {full_name}\n\n"
                f"<b>Куда отправить подарок:</b> {req.target_username}\n"
                f"<b>Сумма:</b> {fmt(req.amount)}⭐\n\n"

                f"<b>Статистика пользователя</b>\n"
                f"Доступный баланс: <b>{fmt(balance)}</b>⭐\n"
                f"Рекламный баланс: <b>{fmt(ad_balance)}</b>⭐\n"
                f"Конвертация / ожидание: <b>{fmt(pending)}</b>⭐\n"
                f"Общий баланс: <b>{fmt(total_balance)}</b>⭐\n"
                f"Всего выведено: <b>{fmt(total_withdrawn)}</b>⭐\n"
                f"Выполнено заданий: <b>{completed_count}</b>\n\n"
                f"<b>Заявок:</b> {index}/{total}"
            )

            await message.answer(
                text,
                parse_mode="HTML",
                reply_markup=admin_request_kb(req.id)
            )


@router.callback_query(F.data.startswith("admin_withdraw_accept:"))
async def admin_withdraw_accept(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("Нет доступа", show_alert=True)

    request_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        req = await session.scalar(
            select(WithdrawRequest).where(
                WithdrawRequest.id == request_id,
                WithdrawRequest.status == "pending"
            )
        )

        if req is None:
            return await callback.answer("Заявка уже обработана", show_alert=True)

        user = await session.scalar(
            select(User).where(User.telegram_id == req.user_id)
        )

        if user is None:
            req.status = "cancelled"
            await session.commit()
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))
        amount = Decimal(str(req.amount or 0))

        if balance < amount:
            return await callback.answer(
                f"Недостаточно баланса у пользователя: {fmt(balance)}⭐",
                show_alert=True
            )

        user.balance = balance - amount
        user.total_withdrawn = Decimal(str(user.total_withdrawn or 0)) + amount

        req.status = "accepted"

        await session.commit()

    try:
        await callback.bot.send_message(
            req.user_id,
            f"✅ Вам было начислено {fmt(req.amount)}⭐"
        )
    except Exception:
        pass

    await callback.message.edit_text(
        f"✅ Заявка принята.\n"
        f"Пользователю начислено: {fmt(req.amount)}⭐"
    )

    await callback.answer()


@router.callback_query(F.data.startswith("admin_withdraw_cancel:"))
async def admin_withdraw_cancel(callback: CallbackQuery):
    if callback.from_user.id not in ADMINS:
        return await callback.answer("Нет доступа", show_alert=True)

    request_id = int(callback.data.split(":")[1])

    async with async_session() as session:
        req = await session.scalar(
            select(WithdrawRequest).where(
                WithdrawRequest.id == request_id,
                WithdrawRequest.status == "pending"
            )
        )

        if req is None:
            return await callback.answer("Заявка уже обработана", show_alert=True)

        req.status = "cancelled"

        await session.commit()

    try:
        await callback.bot.send_message(
            req.user_id,
            "❌ Модерация отменила заявку на вывод."
        )
    except Exception:
        pass

    await callback.message.edit_text("❌ Заявка отменена.")
    await callback.answer()


async def daily_withdraw_notify(bot: Bot):
    while True:
        try:
            async with async_session() as session:
                pending_count = await get_pending_withdraw_count(session)

            for admin_id in ADMINS:
                try:
                    await bot.send_message(
                        admin_id,
                        f"Заявок на вывод: {pending_count}"
                    )
                except Exception:
                    pass

        except Exception as e:
            print(f"daily_withdraw_notify error: {e}")

        await asyncio.sleep(24 * 60 * 60)