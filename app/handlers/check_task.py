from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from app.utils.referrals import try_pay_referral_reward
from app.database.db import async_session
from app.database.models import (
    Task,
    TaskCompletion,
    User
)


router = Router()
def now_utc():
    return datetime.now(timezone.utc)

# =========================
# ПРОВЕРКА ПОДПИСКИ
# =========================

@router.callback_query(
    F.data.startswith("check_task:")
)
async def check_task(
    callback: CallbackQuery,
    bot: Bot
):

    task_id = int(
        callback.data.split(":")[1]
    )


    user_id = callback.from_user.id



    # =========================
    # ПОЛУЧАЕМ ЗАДАНИЕ
    # =========================

    async with async_session() as session:

        result = await session.execute(
            select(Task)
            .where(
                Task.id == task_id
            )
        )

        task = result.scalar_one_or_none()



        if task is None:

            return await callback.answer(
                "❌ Задание не найдено.",
                show_alert=True
            )



        # нельзя выполнять своё задание

        if task.owner_id == user_id:

            return await callback.answer(
                "❌ Нельзя выполнять своё задание.",
                show_alert=True
            )



        # проверяем повторное выполнение

        result = await session.execute(
            select(TaskCompletion)
            .where(
                TaskCompletion.task_id == task_id,
                TaskCompletion.user_id == user_id
            )
        )

        old = result.scalar_one_or_none()

        if old and old.status != "cancelled":
            return await callback.answer(
                "⚠️ Вы уже выполняли это задание.",
                show_alert=True
            )

        if old and old.status == "cancelled":
            await session.delete(old)
            await session.commit()



    # =========================
    # ПРОВЕРКА ПОДПИСКИ
    # =========================

    try:

        member = await bot.get_chat_member(
            chat_id=task.chat_id,
            user_id=user_id
        )


        subscribed = member.status in [
            "member",
            "administrator",
            "creator"
        ]


    except Exception as e:

        print(
            "Ошибка проверки подписки:",
            e
        )

        subscribed = False



    if not subscribed:

        await callback.message.answer(
            "❌ Вы не подписаны на канал.\n\n"
            "Подпишитесь и нажмите кнопку проверки снова."
        )

        return await callback.answer()



    # =========================
    # СОЗДАЕМ НАГРАДУ
    # =========================

    async with async_session() as session:


        # пользователь

        result = await session.execute(
            select(User)
            .where(
                User.telegram_id == user_id
            )
        )

        user = result.scalar_one_or_none()



        if user is None:

            return await callback.answer(
                "❌ Пользователь не найден.",
                show_alert=True
            )



        # создаём замороженную награду

        completion = TaskCompletion(

            task_id=task.id,

            user_id=user_id,

            reward=task.reward,

            status="frozen",

            freeze_until=now_utc() + timedelta(days=7),

            last_check=now_utc(),

            warning_sent=False,

            warning_until=None

        )

        session.add(completion)

        task.completed_users += 1

        task.spent_budget += task.reward

        user.pending_withdraw += task.reward

        await session.commit()
        print("CHECK: before try_pay_referral_reward")
        await try_pay_referral_reward(
            session=session,
            bot=bot,
            user_id=user_id
        )
        print("CHECK: after try_pay_referral_reward")
        await session.commit()


    await callback.message.answer(
        "✅ <b>Задание выполнено!</b>\n\n"

        f"⭐ Награда: <b>{task.reward}</b>\n\n"

        f"❄️ Заморожено: <b>{task.reward}</b> ⭐\n"

        "⏳ Разблокировка через 7 дней.\n\n"

        "⚠️ Не отписывайтесь от канала, "
        "иначе награда может быть отменена.",
        parse_mode="HTML"
    )


    await callback.answer(
        "Подписка подтверждена ✅"
    )