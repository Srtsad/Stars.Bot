import asyncio
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import User, DailyBonus
from app.utils import emoji

router = Router()

DEFAULT_BET = Decimal("0.25")
DAILY_BONUS = Decimal("0.50")

BETS = [
    Decimal("0.25"),
    Decimal("0.50"),
    Decimal("1"),
    Decimal("1.50"),
    Decimal("2"),
]


def now_utc():
    return datetime.now(timezone.utc)


def fmt(value):
    value = Decimal(str(value or 0))
    if value == value.to_integral():
        return str(int(value))
    return str(value.normalize())


def main_bonus_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=" Слоты", callback_data="game_menu:slots",style="primary",icon_custom_emoji_id="5303329611696864388",),
            InlineKeyboardButton(text=" Кости", callback_data="game_menu:dice",style="primary",icon_custom_emoji_id="5260547274957672345",),
        ],
        [
            InlineKeyboardButton(text=" Баскетбол", callback_data="game_menu:basket",style="primary",icon_custom_emoji_id="5303284961216854725",),
            InlineKeyboardButton(text=" Боулинг", callback_data="game_menu:bowling",style="primary",icon_custom_emoji_id="5445250552520800187",),
        ],
        [
            InlineKeyboardButton(text=" Получить ежедневный бонус", callback_data="daily_bonus",style="success",icon_custom_emoji_id="5850323366476519158",),
        ],
    ])


def game_kb(game: str, bet: Decimal):
    bet_text = fmt(bet)

    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{bet_text} | Изменить ставку",
                icon_custom_emoji_id="4983746717313664194",
                callback_data=f"change_bet:{game}"
            )
        ],
        [
            InlineKeyboardButton(
                text="Бросить",
                callback_data=f"play_game:{game}:{bet_text}",
                icon_custom_emoji_id="6037514847443227774"
            ),
            InlineKeyboardButton(
                text="Назад",
                callback_data="bonus_back",
                icon_custom_emoji_id="6039539366177541657"
            ),
        ],
    ])


def choose_bet_kb(game: str):
    keyboard = []

    row = []
    for bet in BETS:
        row.append(
            InlineKeyboardButton(
                text=f"{fmt(bet)}",
                icon_custom_emoji_id="4983746717313664194",
                callback_data=f"set_bet:{game}:{fmt(bet)}"
            )
        )

        if len(row) == 3:
            keyboard.append(row)
            row = []

    if row:
        keyboard.append(row)

    keyboard.append([
        InlineKeyboardButton(text="Назад", callback_data=f"game_menu:{game}",icon_custom_emoji_id="6039539366177541657")
    ])

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def get_user(session, user_id: int):
    return await session.scalar(
        select(User).where(User.telegram_id == user_id)
    )


def game_text(game: str, balance: Decimal):
    if game == "slots":
        return (
            f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}\n\n"
            "🎰️ Вращайте и выбивайте выигрышную комбинацию\n\n"
            "7️⃣7️⃣7️⃣ – 7.0x\n"
            "7️⃣7️⃣▫️ – 4.0x\n"
            "Три одинаковых – 5.0x\n"
            "Два одинаковых в ряд – 2.0x\n\n"
            f"{emoji.s11} Удачи в игре!"
        )

    if game == "dice":
        return (
            f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}\n\n"
            "🎲️ Бросайте кости и испытывайте свою удачу\n\n"
            "Выигрыши:\n"
            "• 6️⃣ — 1.5x\n"
            "• 5️⃣ — 1.3x\n"
            "• 4️⃣ — 1.3x\n\n"
            f"{emoji.s11} Удачи в игре!"
        )

    if game == "basket":
        return (
            f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}\n\n"
            "🏀 Забросьте мяч в корзину, чтобы выиграть. Размер выигрыша зависит от качества броска:\n\n"
            "• Чистое попадание — 2.3x\n"
            "• Обычное попадание — 1.5x\n\n"
            f"{emoji.s11} Удачи в игре!"
        )

    if game == "bowling":
        return (
            f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}\n\n"
            "🎳️ Выбейте страйк и выиграйте от ставки\n\n"
            "Комбинации и выигрыши:\n"
            "• Страйк — 3.0x\n"
            "• Одна кегля осталась — 1.8x\n\n"
            f"{emoji.s11} Удачи в игре!"
        )

    return "Игра не найдена."


def dice_emoji(game: str):
    if game == "slots":
        return "🎰"
    if game == "dice":
        return "🎲"
    if game == "basket":
        return "🏀"
    if game == "bowling":
        return "🎳"
    return "🎲"


def slot_reels(value: int):
    symbols = ["bar", "grape", "lemon", "seven"]
    value -= 1

    left = symbols[value & 3]
    center = symbols[(value >> 2) & 3]
    right = symbols[(value >> 4) & 3]

    return left, center, right


def get_multiplier(game: str, value: int):
    if game == "slots":
        left, center, right = slot_reels(value)

        if left == center == right == "seven":
            return Decimal("7.0")

        if left == "seven" and center == "seven" and right != "seven":
            return Decimal("4.0")

        if left == center == right:
            return Decimal("5.0")

        if left == center or center == right:
            return Decimal("2.0")

        return Decimal("0")

    if game == "dice":
        if value == 6:
            return Decimal("1.5")
        if value in [4, 5]:
            return Decimal("1.3")
        return Decimal("0")

    if game == "basket":
        if value == 5:
            return Decimal("2.3")
        if value == 4:
            return Decimal("1.5")
        return Decimal("0")

    if game == "bowling":
        if value == 6:
            return Decimal("3.0")
        if value == 5:
            return Decimal("1.8")
        return Decimal("0")

    return Decimal("0")


@router.message(F.text == "Бонус и игры")
async def bonus_games_menu(message: Message):
    user_id = message.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await message.answer("Пользователь не найден.")

        balance = Decimal(str(user.balance or 0))

    await message.answer(
        f"{emoji.s9}Здесь Вы можете забрать ежедневный бонус 0.5{emoji.s8} или испытать удачу!\n\n"
        f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}",
        parse_mode="HTML",
        reply_markup=main_bonus_kb()
    )


@router.callback_query(F.data == "bonus_back")
async def bonus_back(callback: CallbackQuery):
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))

    await callback.message.edit_text(
        f"{emoji.s9}Здесь Вы можете забрать ежедневный бонус 0.5{emoji.s8} или испытать удачу!\n\n"
        f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}",
        parse_mode="HTML",
        reply_markup=main_bonus_kb()
    )

    await callback.answer()


@router.callback_query(F.data.startswith("game_menu:"))
async def open_game_menu(callback: CallbackQuery):
    game = callback.data.split(":")[1]
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))

    await callback.message.edit_text(
        game_text(game, balance),
        parse_mode="HTML",
        reply_markup=game_kb(game, DEFAULT_BET)
    )

    await callback.answer()


@router.callback_query(F.data.startswith("change_bet:"))
async def change_bet(callback: CallbackQuery):
    game = callback.data.split(":")[1]

    await callback.message.edit_text(
        "Выберите ставку:",
        reply_markup=choose_bet_kb(game)
    )

    await callback.answer()


@router.callback_query(F.data.startswith("set_bet:"))
async def set_bet(callback: CallbackQuery):
    _, game, bet_raw = callback.data.split(":")
    bet = Decimal(bet_raw)
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))

    await callback.message.edit_text(
        game_text(game, balance),
        parse_mode="HTML",
        reply_markup=game_kb(game, bet)
    )

    await callback.answer()


@router.callback_query(F.data.startswith("play_game:"))
async def play_game(callback: CallbackQuery):
    _, game, bet_raw = callback.data.split(":")
    bet = Decimal(bet_raw)
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        balance = Decimal(str(user.balance or 0))

        if balance < bet:
            return await callback.answer(
                f"Недостаточно баланса. У вас {fmt(balance)}{emoji.s8}",
                show_alert=True
            )

        user.balance = balance - bet
        await session.commit()

    await callback.answer()

    dice_message = await callback.message.answer_dice(
        emoji=dice_emoji(game)
    )

    await asyncio.sleep(4)

    value = dice_message.dice.value
    multiplier = get_multiplier(game, value)

    win_amount = (bet * multiplier).quantize(Decimal("0.01"))

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return

        if win_amount > 0:
            user.balance = Decimal(str(user.balance or 0)) + win_amount

        await session.commit()

        balance_after = Decimal(str(user.balance or 0))

    if win_amount > 0:
        result_text = (
            f"{emoji.s9}Вы выиграли <b>{fmt(win_amount)}</b>{emoji.s8}\n"
            f"Множитель: <b>{fmt(multiplier)}x</b>\n\n"
            f"Баланс: <b>{fmt(balance_after)}</b>{emoji.s8}"
        )
    else:
        result_text = (
            f"{emoji.s10}Вы проиграли <b>{fmt(bet)}</b>{emoji.s8}\n\n"
            f"Баланс: <b>{fmt(balance_after)}</b>{emoji.s8}"
        )

    await callback.message.answer(
        result_text,
        parse_mode="HTML",
        reply_markup=game_kb(game, bet)
    )


@router.callback_query(F.data == "daily_bonus")
async def daily_bonus(callback: CallbackQuery):
    user_id = callback.from_user.id

    async with async_session() as session:
        user = await get_user(session, user_id)

        if user is None:
            return await callback.answer("Пользователь не найден", show_alert=True)

        bonus = await session.scalar(
            select(DailyBonus).where(DailyBonus.user_id == user_id)
        )

        current_time = now_utc()

        if bonus and bonus.last_claim:
            next_claim = bonus.last_claim + timedelta(days=1)

            if current_time < next_claim:
                left = next_claim - current_time
                hours = int(left.total_seconds() // 3600)
                minutes = int((left.total_seconds() % 3600) // 60)

                return await callback.answer(
                    f"Бонус уже получен. Следующий через {hours}ч {minutes}м",
                    show_alert=True
                )

        if bonus is None:
            bonus = DailyBonus(
                user_id=user_id,
                last_claim=current_time
            )
            session.add(bonus)
        else:
            bonus.last_claim = current_time

        user.balance = Decimal(str(user.balance or 0)) + DAILY_BONUS

        await session.commit()

        balance = Decimal(str(user.balance or 0))

    await callback.message.edit_text(
        f"Ежедневный бонус получен: <b>{fmt(DAILY_BONUS)}</b>{emoji.s8}\n\n"
        f"Баланс: <b>{fmt(balance)}</b>{emoji.s8}",
        parse_mode="HTML",
        reply_markup=main_bonus_kb()
    )

    await callback.answer()