import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import Task, TaskCompletion, User
from app.utils import emoji
router = Router()


def now():
    return datetime.now(timezone.utc)


def make_aware(dt):
    if dt is None:
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)

    return dt


def dec(value):
    return Decimal(str(value or 0))


def safe_minus(value, amount):
    result = dec(value) - dec(amount)
    if result < 0:
        return Decimal("0.00")
    return result


def sub_kb(task: Task, completion_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔗 Подписаться", url=task.invite_link)],
        [
            InlineKeyboardButton(
                text=" Я подписался",
                style="success",
                icon_custom_emoji_id="5319073291061730002",
                callback_data=f"restore_reward:{completion_id}"
            ),
            InlineKeyboardButton(
                text=" Отказаться",
                style="danger",
                icon_custom_emoji_id="5319260826513742496",
                callback_data=f"cancel_reward:{completion_id}"
            ),
        ]
    ])


async def is_subscribed(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
        return member.status in ["member", "administrator", "creator"]
    except Exception as e:
        print("Ошибка проверки подписки:", e)
        return False


async def freeze_checker(bot: Bot):
    while True:
        async with async_session() as session:
            result = await session.execute(
                select(TaskCompletion).where(
                    TaskCompletion.status.in_(["frozen", "warning"])
                )
            )
            completions = result.scalars().all()

            for completion in completions:
                task_result = await session.execute(
                    select(Task).where(Task.id == completion.task_id)
                )
                task = task_result.scalar_one_or_none()

                user_result = await session.execute(
                    select(User).where(User.telegram_id == completion.user_id)
                )
                user = user_result.scalar_one_or_none()

                if not task or not user:
                    continue

                freeze_until = make_aware(completion.freeze_until)
                warning_until = make_aware(completion.warning_until)

                subscribed = await is_subscribed(
                    bot,
                    task.chat_id,
                    completion.user_id
                )

                # =========================
                # 7 ДНЕЙ ПРОШЛО
                # =========================
                if freeze_until and freeze_until <= now():

                    if subscribed:
                        completion.status = "unlocked"
                        completion.last_check = now()

                        # ВАЖНО:
                        # НЕ переводим в user.balance
                        # Деньги остаются в user.pending_withdraw = Конвертация

                        await bot.send_message(
                            completion.user_id,
                            f"{emoji.s32} Награда прошла проверку!\n\n"
                            f"{emoji.s33} В конвертации: +{completion.reward}\n\n"
                            "Теперь эти звёзды доступны в разделе конвертации."
                        )

                    else:
                        completion.status = "cancelled"

                        user.pending_withdraw = safe_minus(
                            user.pending_withdraw,
                            completion.reward
                        )

                        await bot.send_message(
                            completion.user_id,
                            f"{emoji.s33} Награда отменена.\n\n"
                            "Вы не были подписаны на канал во время проверки."
                        )

                    continue

                # =========================
                # ВСЁ НОРМАЛЬНО, ПОДПИСАН
                # =========================
                if subscribed:
                    completion.last_check = now()

                    if completion.status == "warning":
                        completion.status = "frozen"
                        completion.warning_sent = False
                        completion.warning_until = None

                        await bot.send_message(
                            completion.user_id,
                            f"{emoji.s32} Подписка восстановлена.\n\n"
                            "Замороженная награда сохранена."
                        )

                    continue

                # =========================
                # ОТПИСАЛСЯ ПЕРВЫЙ РАЗ
                # =========================
                if completion.status == "frozen":
                    completion.status = "warning"
                    completion.warning_sent = True
                    completion.warning_until = now() + timedelta(hours=24)

                    await bot.send_message(
                        completion.user_id,
                        f"{emoji.s33} Вы отписались от канала.\n\n"
                        "Чтобы сохранить награду, подпишитесь снова "
                        "в течение 24 часов.\n\n"
                        "Если нажать «Отказаться», награда будет отменена.",
                        reply_markup=sub_kb(task, completion.id)
                    )

                    continue

                # =========================
                # 24 ЧАСА ПРОШЛО
                # =========================
                if completion.status == "warning":
                    if warning_until and warning_until <= now():
                        completion.status = "cancelled"

                        user.pending_withdraw = safe_minus(
                            user.pending_withdraw,
                            completion.reward
                        )

                        await bot.send_message(
                            completion.user_id,
                            f"{emoji.s33} Награда отменена.\n\n"
                            "Вы не восстановили подписку за 24 часа."
                        )

            await session.commit()

        await asyncio.sleep(10)


@router.callback_query(F.data.startswith("restore_reward:"))
async def restore_reward(callback: CallbackQuery, bot: Bot):
    completion_id = int(callback.data.split(":")[1])
    user_id = callback.from_user.id

    async with async_session() as session:
        result = await session.execute(
            select(TaskCompletion).where(TaskCompletion.id == completion_id)
        )
        completion = result.scalar_one_or_none()

        if not completion or completion.user_id != user_id:
            return await callback.answer(
                f"{emoji.s33} Награда не найдена.",
                show_alert=True
            )

        task_result = await session.execute(
            select(Task).where(Task.id == completion.task_id)
        )
        task = task_result.scalar_one_or_none()

        if not task:
            return await callback.answer(
                f"{emoji.s33} Задание не найдено.",
                show_alert=True
            )

        subscribed = await is_subscribed(bot, task.chat_id, user_id)

        if not subscribed:
            return await callback.answer(
                f"{emoji.s33} Вы всё ещё не подписаны.",
                show_alert=True
            )

        completion.status = "frozen"
        completion.warning_sent = False
        completion.warning_until = None
        completion.last_check = now()

        await session.commit()

    await callback.message.answer(
        f"{emoji.s32} Подписка подтверждена.\n\n"
        "Замороженная награда сохранена."
    )

    await callback.answer()


@router.callback_query(F.data.startswith("cancel_reward:"))
async def cancel_reward(callback: CallbackQuery):
    completion_id = int(callback.data.split(":")[1])
    user_id = callback.from_user.id

    async with async_session() as session:
        result = await session.execute(
            select(TaskCompletion).where(TaskCompletion.id == completion_id)
        )
        completion = result.scalar_one_or_none()

        if not completion or completion.user_id != user_id:
            return await callback.answer(
                f"{emoji.s33} Награда не найдена.",
                show_alert=True
            )

        user_result = await session.execute(
            select(User).where(User.telegram_id == user_id)
        )
        user = user_result.scalar_one_or_none()

        completion.status = "cancelled"
        completion.warning_sent = False
        completion.warning_until = None

        if user:
            user.pending_withdraw = safe_minus(
                user.pending_withdraw,
                completion.reward
            )

        await session.commit()

    await callback.message.answer(
        f"{emoji.s33} Замороженная награда отменена.\n\n"
        "Теперь это задание снова может появиться в списке заданий."
    )

    await callback.answer()