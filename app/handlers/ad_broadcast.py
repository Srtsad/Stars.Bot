from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from sqlalchemy import select

from app.database.db import async_session
from app.database.models import (
    Subscription,
    User,
)
from app.database.op_models import (
    OPGroup,
    OPSource,
)


router = Router(
    name="owner_ad_broadcast"
)

logger = logging.getLogger(
    "owner_ad_broadcast"
)


# =========================================================
# CONFIG
# =========================================================

OWNER_ID = int(
    os.getenv(
        "BROADCAST_OWNER_ID",
        os.getenv(
            "PROMO_OWNER_ID",
            "0",
        ),
    )
)

SEND_DELAY_SECONDS = 0.05


# =========================================================
# FSM
# =========================================================

class BroadcastState(StatesGroup):
    waiting_content = State()
    waiting_confirmation = State()


# =========================================================
# HELPERS
# =========================================================

def is_owner(
    user_id: int,
) -> bool:
    return (
        OWNER_ID > 0
        and user_id == OWNER_ID
    )


def target_name(
    target: str,
) -> str:
    names = {
        "users": "Рассылка в самом боте",
        "groups": "Рассылка в чатах",
        "channels": "Рассылка в каналах",
        "all": "Рассылка везде",
    }

    return names.get(
        target,
        "Неизвестно",
    )


def broadcast_menu_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🤖 Рассылка в самом боте",
                    callback_data="broadcast:target:users",
                )
            ],
            [
                InlineKeyboardButton(
                    text="💬 Рассылка в чатах",
                    callback_data="broadcast:target:groups",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📢 Рассылка в каналах",
                    callback_data="broadcast:target:channels",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🌐 Рассылка везде",
                    callback_data="broadcast:target:all",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Закрыть",
                    callback_data="broadcast:cancel",
                )
            ],
        ]
    )


def confirm_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Начать рассылку",
                    callback_data="broadcast:confirm",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Изменить сообщение",
                    callback_data="broadcast:change",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="broadcast:cancel",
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


async def get_user_targets() -> set[int]:
    async with async_session() as session:
        user_ids = (
            await session.execute(
                select(
                    User.telegram_id
                ).where(
                    User.telegram_id.is_not(
                        None
                    )
                )
            )
        ).scalars().all()

    return {
        int(user_id)
        for user_id in user_ids
        if user_id
    }


async def get_group_targets() -> set[int]:
    async with async_session() as session:
        chat_ids = (
            await session.execute(
                select(
                    OPGroup.chat_id
                )
            )
        ).scalars().all()

    return {
        int(chat_id)
        for chat_id in chat_ids
        if chat_id
    }


async def get_possible_channel_ids() -> set[int]:
    async with async_session() as session:
        op_source_ids = (
            await session.execute(
                select(
                    OPSource.source_chat_id
                ).where(
                    OPSource.source_chat_id.is_not(
                        None
                    )
                )
            )
        ).scalars().all()

        subscription_ids = (
            await session.execute(
                select(
                    Subscription.chat_id
                ).where(
                    Subscription.chat_id.is_not(
                        None
                    )
                )
            )
        ).scalars().all()

    result = {
        int(chat_id)
        for chat_id in (
            list(op_source_ids)
            + list(subscription_ids)
        )
        if chat_id
    }

    return result


async def get_channel_targets(
    bot: Bot,
) -> set[int]:
    possible_ids = (
        await get_possible_channel_ids()
    )

    channels: set[int] = set()

    for chat_id in possible_ids:
        try:
            chat = await bot.get_chat(
                chat_id
            )

            if chat.type == ChatType.CHANNEL:
                channels.add(
                    chat_id
                )

        except Exception:
            continue

    return channels


async def resolve_targets(
    bot: Bot,
    target: str,
) -> set[int]:
    if target == "users":
        return await get_user_targets()

    if target == "groups":
        return await get_group_targets()

    if target == "channels":
        return await get_channel_targets(
            bot
        )

    if target == "all":
        users = await get_user_targets()
        groups = await get_group_targets()
        channels = await get_channel_targets(
            bot
        )

        return (
            users
            | groups
            | channels
        )

    return set()


async def copy_broadcast_message(
    bot: Bot,
    target_chat_id: int,
    source_chat_id: int,
    source_message_id: int,
) -> bool:
    while True:
        try:
            await bot.copy_message(
                chat_id=target_chat_id,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )

            return True

        except TelegramRetryAfter as error:
            await asyncio.sleep(
                float(
                    error.retry_after
                )
                + 1
            )

        except (
            TelegramForbiddenError,
            TelegramBadRequest,
        ):
            return False

        except Exception:
            logger.exception(
                "Ошибка рассылки в chat_id=%s",
                target_chat_id,
            )

            return False


async def run_broadcast(
    bot: Bot,
    targets: set[int],
    source_chat_id: int,
    source_message_id: int,
) -> tuple[int, int]:
    sent_count = 0
    failed_count = 0

    for target_chat_id in targets:
        success = await copy_broadcast_message(
            bot=bot,
            target_chat_id=target_chat_id,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
        )

        if success:
            sent_count += 1
        else:
            failed_count += 1

        await asyncio.sleep(
            SEND_DELAY_SECONDS
        )

    return (
        sent_count,
        failed_count,
    )


# =========================================================
# OWNER MENU
# =========================================================

@router.message(
    Command("реклама")
)
async def broadcast_menu(
    message: Message,
    state: FSMContext,
):
    if not is_owner(
        message.from_user.id
    ):
        return

    await state.clear()

    await message.answer(
        "<b>📣 Управление рекламной рассылкой</b>\n\n"

        "Выберите, куда отправить рекламное сообщение.\n\n"

        "Можно рассылать:\n"
        "• обычный текст;\n"
        "• фото с подписью;\n"
        "• видео;\n"
        "• GIF;\n"
        "• документ;\n"
        "• голосовое сообщение;\n"
        "• любое другое сообщение Telegram.\n\n"

        "Перед запуском бот покажет предпросмотр "
        "и попросит подтверждение.",
        parse_mode="HTML",
        reply_markup=broadcast_menu_keyboard(),
    )


@router.callback_query(
    F.data.startswith(
        "broadcast:target:"
    )
)
async def choose_broadcast_target(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    target = callback.data.rsplit(
        ":",
        1,
    )[1]

    if target not in {
        "users",
        "groups",
        "channels",
        "all",
    }:
        return await callback.answer(
            "Неверный тип рассылки.",
            show_alert=True,
        )

    await state.clear()

    await state.update_data(
        target=target
    )

    await state.set_state(
        BroadcastState.waiting_content
    )

    await safe_edit(
        callback,
        "<b>📨 Отправьте рекламное сообщение</b>\n\n"

        f"Выбрано: <b>{target_name(target)}</b>\n\n"

        "Отправьте сообщение, которое нужно разослать.\n"
        "Бот сохранит его форматирование и вложение.",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отмена",
                        callback_data="broadcast:cancel",
                    )
                ]
            ]
        ),
    )

    await callback.answer()


# =========================================================
# RECEIVE CONTENT
# =========================================================

@router.message(
    BroadcastState.waiting_content
)
async def receive_broadcast_content(
    message: Message,
    state: FSMContext,
):
    if not is_owner(
        message.from_user.id
    ):
        return

    if (
        message.text
        and message.text.startswith("/")
    ):
        return await message.answer(
            "❌ Отправьте рекламное сообщение, "
            "а не команду."
        )

    data = await state.get_data()

    target = data.get(
        "target"
    )

    if target not in {
        "users",
        "groups",
        "channels",
        "all",
    }:
        await state.clear()

        return await message.answer(
            "❌ Тип рассылки потерян. "
            "Запустите /реклама заново."
        )

    await state.update_data(
        source_chat_id=message.chat.id,
        source_message_id=message.message_id,
    )

    await state.set_state(
        BroadcastState.waiting_confirmation
    )

    await message.answer(
        "<b>👁 Предпросмотр сообщения:</b>",
        parse_mode="HTML",
    )

    try:
        await message.bot.copy_message(
            chat_id=message.chat.id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )

    except Exception:
        return await message.answer(
            "❌ Не удалось создать предпросмотр."
        )

    await message.answer(
        "<b>Подтвердите рассылку</b>\n\n"

        f"Направление: "
        f"<b>{target_name(target)}</b>\n\n"

        "После подтверждения сообщение начнёт "
        "отправляться получателям.",
        parse_mode="HTML",
        reply_markup=confirm_keyboard(),
    )


# =========================================================
# CHANGE CONTENT
# =========================================================

@router.callback_query(
    F.data == "broadcast:change"
)
async def change_broadcast_content(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    data = await state.get_data()

    target = data.get(
        "target"
    )

    if target not in {
        "users",
        "groups",
        "channels",
        "all",
    }:
        await state.clear()

        return await callback.answer(
            "Данные рассылки потеряны.",
            show_alert=True,
        )

    await state.set_state(
        BroadcastState.waiting_content
    )

    await safe_edit(
        callback,
        "<b>🔄 Отправьте новое рекламное сообщение</b>\n\n"

        f"Направление: "
        f"<b>{target_name(target)}</b>",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отмена",
                        callback_data="broadcast:cancel",
                    )
                ]
            ]
        ),
    )

    await callback.answer()


# =========================================================
# CONFIRM BROADCAST
# =========================================================

@router.callback_query(
    F.data == "broadcast:confirm"
)
async def confirm_broadcast(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    data = await state.get_data()

    target = data.get(
        "target"
    )

    source_chat_id = data.get(
        "source_chat_id"
    )

    source_message_id = data.get(
        "source_message_id"
    )

    if (
        target not in {
            "users",
            "groups",
            "channels",
            "all",
        }
        or source_chat_id is None
        or source_message_id is None
    ):
        await state.clear()

        return await callback.answer(
            "Данные рассылки потеряны.",
            show_alert=True,
        )

    await state.clear()

    await safe_edit(
        callback,
        "<b>⏳ Рассылка запущена</b>\n\n"
        "Собираю список получателей...",
        None,
    )

    await callback.answer()

    targets = await resolve_targets(
        bot=bot,
        target=target,
    )

    if not targets:
        return await callback.message.answer(
            "<b>❌ Получатели не найдены</b>\n\n"
            "Для выбранного направления нет доступных чатов.",
            parse_mode="HTML",
        )

    await callback.message.answer(
        "<b>📤 Начинаю отправку</b>\n\n"

        f"Направление: "
        f"<b>{target_name(target)}</b>\n"

        f"Получателей найдено: "
        f"<b>{len(targets)}</b>",
        parse_mode="HTML",
    )

    sent_count, failed_count = (
        await run_broadcast(
            bot=bot,
            targets=targets,
            source_chat_id=int(
                source_chat_id
            ),
            source_message_id=int(
                source_message_id
            ),
        )
    )

    await callback.message.answer(
        "<b>✅ Рассылка завершена</b>\n\n"

        f"Направление: "
        f"<b>{target_name(target)}</b>\n\n"

        f"Всего получателей: "
        f"<b>{len(targets)}</b>\n"

        f"Успешно отправлено: "
        f"<b>{sent_count}</b>\n"

        f"Не удалось отправить: "
        f"<b>{failed_count}</b>",
        parse_mode="HTML",
        reply_markup=broadcast_menu_keyboard(),
    )


# =========================================================
# CANCEL
# =========================================================

@router.callback_query(
    F.data == "broadcast:cancel"
)
async def cancel_broadcast(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await state.clear()

    await safe_edit(
        callback,
        "<b>📣 Рассылка отменена</b>\n\n"
        "Выберите новое направление рассылки.",
        broadcast_menu_keyboard(),
    )

    await callback.answer()