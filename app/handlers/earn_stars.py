from decimal import Decimal

from aiogram import Router, F
from aiogram.types import Message
from sqlalchemy import select, func
from app.utils import emoji
from app.database.db import async_session
from app.database.models import User


router = Router()

BOT_USERNAME = "FreeStarsV_bot"
REF_REWARD = Decimal("0.50")


def fmt(value):
    value = Decimal(str(value or 0))

    if value == value.to_integral():
        return str(int(value))

    return str(value.normalize())


@router.message(F.text == "Заработать звёзды")
async def earn_stars(message: Message):
    user_id = message.from_user.id

    async with async_session() as session:
        user = await session.scalar(
            select(User).where(User.telegram_id == user_id)
        )

        if user is None:
            return await message.answer("Пользователь не найден.")

        invited_count = await session.scalar(
            select(func.count(User.id)).where(
                User.referrer_id == user_id,
                User.referral_rewarded == True
            )
        )

    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"

    text = (
        "<b>Реферальная программа</b>\n\n"

        f"Приглашайте пользователей в бота и получайте "
        f"<b>{fmt(REF_REWARD)}{emoji.s9}</b> за каждого, кто выполнит своё первое задание.\n\n"

        "<blockquote>"
        "Ваша реферальная ссылка\n"
        f"{ref_link}"
        "</blockquote>\n\n"

        "<b>Как использовать ссылку</b>\n"
        "• Отправьте друзьям в личные сообщения\n"
        "• Разместите в Telegram-канале\n"
        "• Опубликуйте в чатах и комментариях\n"
        "• Поделитесь в социальных сетях\n\n"

        "<blockquote>"
        f"Приглашено пользователей: {invited_count or 0}"
        "</blockquote>"
    )

    await message.answer(
        text,
        parse_mode="HTML"
    )