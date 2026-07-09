from decimal import Decimal

from aiogram import Bot
from sqlalchemy import select, func

from app.database.models import User, TaskCompletion
from app.utils import emoji

REF_REWARD = Decimal("0.50")


async def try_pay_referral_reward(session, bot: Bot, user_id: int):
    print("REF FUNCTION START")
    user = await session.scalar(
        select(User).where(User.telegram_id == user_id)
    )

    if user is None:
        print("REF: user not found")
        return

    if user.referrer_id is None:
        print("REF: no referrer")
        return

    if user.referral_rewarded:
        print("REF: already rewarded")
        return

    if user.referrer_id == user.telegram_id:
        print("REF: self referral")
        return

    completed_count = await session.scalar(
        select(func.count(TaskCompletion.id)).where(
            TaskCompletion.user_id == user.telegram_id,
            TaskCompletion.status.in_(
                [
                    "frozen",
                    "warning",
                    "unlocked",
                    "approved"
                ]
            )
        )
    )

    print(f"REF: completed_count = {completed_count}")

    if not completed_count or completed_count < 1:
        print("REF: no completed tasks")
        return

    referrer = await session.scalar(
        select(User).where(User.telegram_id == user.referrer_id)
    )

    if referrer is None:
        print("REF: referrer not found")
        return

    referrer.balance = Decimal(str(referrer.balance or 0)) + REF_REWARD
    user.referral_rewarded = True

    await session.flush()

    print(
        f"REF SUCCESS: {user.telegram_id} -> {referrer.telegram_id} (+{REF_REWARD})"
    )

    try:
        await bot.send_message(
            chat_id=referrer.telegram_id,
            text=(
                f"{emoji.s9} <b>Вам начислена реферальная награда!</b>\n\n"
                f"Вы получили <b>{REF_REWARD}</b>{emoji.s14} за приглашённого пользователя."
            ),
            parse_mode="HTML"
        )
    except Exception as e:
        print("REF: send_message error:", e)