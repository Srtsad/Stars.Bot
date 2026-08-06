from __future__ import annotations

import os
import re
from contextlib import suppress
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.database.db import async_session
from app.database.op_models import OPBotToken


router = Router(
    name="op_connected_bots"
)


BOT_TOKEN_RE = re.compile(
    r"^\d{6,12}:[A-Za-z0-9_-]{20,}$"
)


class ConnectedBotState(StatesGroup):
    waiting_token = State()


def get_fernet() -> Fernet:
    key = os.getenv(
        "OP_ENCRYPTION_KEY",
        "",
    ).strip()

    if not key:
        raise RuntimeError(
            "Добавьте OP_ENCRYPTION_KEY в .env"
        )

    try:
        return Fernet(
            key.encode()
        )

    except Exception as error:
        raise RuntimeError(
            "OP_ENCRYPTION_KEY имеет неверный формат"
        ) from error


def encrypt_token(
    token: str,
) -> str:
    return (
        get_fernet()
        .encrypt(token.encode())
        .decode()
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


def connected_bots_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Добавить бота",
                    callback_data="op:bot_add",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Подключённые боты",
                    callback_data="op:bot_list",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="op:menu",
                )
            ],
        ]
    )


def bot_manage_keyboard(
    row_id: int,
    active: bool,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=(
                        "Отключить"
                        if active
                        else "Включить"
                    ),
                    callback_data=(
                        f"op:bot_toggle:{row_id}"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Обновить токен",
                    callback_data=(
                        f"op:bot_update:{row_id}"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Удалить бота",
                    callback_data=(
                        f"op:bot_delete_ask:{row_id}"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="op:bot_list",
                )
            ],
        ]
    )


@router.callback_query(
    F.data == "op:add_bot"
)
async def connected_bots_menu(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    await safe_edit(
        callback,
        "<b>Подключение ботов</b>\n\n"

        "Добавьте API-токен своего бота.\n\n"

        "Токен используется только для проверки "
        "данных бота через Telegram API и хранится "
        "в зашифрованном виде.\n\n"

        "Polling подключённого бота не запускается, "
        "поэтому работа вашего бота не прерывается.",
        connected_bots_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data == "op:bot_add"
)
async def ask_bot_token(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    await state.set_state(
        ConnectedBotState.waiting_token
    )

    await state.update_data(
        updating_id=None
    )

    await callback.message.answer(
        "<b>Отправьте API-токен бота</b>\n\n"

        "Сообщение будет удалено сразу после получения.\n\n"

        "Токен только сохраняется. PR STARS не запускает "
        "polling подключённого бота.",
        parse_mode="HTML",
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:bot_update:")
)
async def ask_update_token(
    callback: CallbackQuery,
    state: FSMContext,
):
    try:
        row_id = int(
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
        connected_bot = await session.scalar(
            select(OPBotToken).where(
                OPBotToken.id == row_id,
                OPBotToken.owner_id
                == callback.from_user.id,
            )
        )

    if connected_bot is None:
        return await callback.answer(
            "Бот не найден.",
            show_alert=True,
        )

    await state.clear()

    await state.set_state(
        ConnectedBotState.waiting_token
    )

    await state.update_data(
        updating_id=row_id
    )

    await callback.message.answer(
        f"<b>Обновление токена "
        f"@{escape(connected_bot.username)}</b>\n\n"

        "Отправьте новый API-токен.",
        parse_mode="HTML",
    )

    await callback.answer()


@router.message(
    ConnectedBotState.waiting_token
)
async def save_connected_bot(
    message: Message,
    state: FSMContext,
):
    token = (
        message.text or ""
    ).strip()

    with suppress(Exception):
        await message.delete()

    if not BOT_TOKEN_RE.fullmatch(token):
        return await message.answer(
            "❌ Неверный формат API-токена.\n\n"
            "Проверьте токен в @BotFather "
            "и отправьте его ещё раз."
        )

    test_bot = Bot(
        token=token
    )

    try:
        bot_info = await test_bot.get_me()

    except Exception:
        return await message.answer(
            "❌ Telegram отклонил этот API-токен."
        )

    finally:
        with suppress(Exception):
            await test_bot.session.close()

    try:
        encrypted_token = encrypt_token(
            token
        )

    except RuntimeError as error:
        await state.clear()

        return await message.answer(
            f"❌ {escape(str(error))}",
            parse_mode="HTML",
        )

    data = await state.get_data()

    updating_id = data.get(
        "updating_id"
    )

    async with async_session() as session:
        existing_by_bot_id = await session.scalar(
            select(OPBotToken).where(
                OPBotToken.bot_id
                == bot_info.id
            )
        )

        if updating_id is not None:
            connected_bot = await session.scalar(
                select(OPBotToken)
                .where(
                    OPBotToken.id
                    == int(updating_id),

                    OPBotToken.owner_id
                    == message.from_user.id,
                )
                .with_for_update()
            )

            if connected_bot is None:
                await state.clear()

                return await message.answer(
                    "❌ Бот не найден."
                )

            if (
                existing_by_bot_id is not None
                and existing_by_bot_id.id
                != connected_bot.id
            ):
                return await message.answer(
                    "❌ Этот бот уже добавлен."
                )

            connected_bot.bot_id = (
                bot_info.id
            )

            connected_bot.username = (
                bot_info.username
                or str(bot_info.id)
            )

            connected_bot.encrypted_token = (
                encrypted_token
            )

            connected_bot.active = True

        else:
            if existing_by_bot_id is not None:
                if (
                    existing_by_bot_id.owner_id
                    != message.from_user.id
                ):
                    return await message.answer(
                        "❌ Этот бот уже добавлен "
                        "другим владельцем."
                    )

                connected_bot = (
                    existing_by_bot_id
                )

                connected_bot.username = (
                    bot_info.username
                    or str(bot_info.id)
                )

                connected_bot.encrypted_token = (
                    encrypted_token
                )

                connected_bot.active = True

            else:
                connected_bot = OPBotToken(
                    owner_id=message.from_user.id,
                    bot_id=bot_info.id,
                    username=(
                        bot_info.username
                        or str(bot_info.id)
                    ),
                    encrypted_token=encrypted_token,
                    active=True,
                )

                session.add(
                    connected_bot
                )

        await session.commit()

        row_id = connected_bot.id

    await state.clear()

    username = (
        bot_info.username
        or str(bot_info.id)
    )

    await message.answer(
        "<b>✅ Бот добавлен</b>\n\n"

        f"Бот: <b>@{escape(username)}</b>\n"
        f"ID: <code>{bot_info.id}</code>\n\n"

        "Токен сохранён. Бот считается активным "
        "для создания ОП-переходника.",
        parse_mode="HTML",
        reply_markup=bot_manage_keyboard(
            row_id=row_id,
            active=True,
        ),
    )


@router.callback_query(
    F.data == "op:bot_list"
)
async def bot_list(
    callback: CallbackQuery,
):
    async with async_session() as session:
        bots = (
            await session.execute(
                select(OPBotToken)
                .where(
                    OPBotToken.owner_id
                    == callback.from_user.id
                )
                .order_by(
                    OPBotToken.id.desc()
                )
            )
        ).scalars().all()

    text = [
        "<b>Подключённые боты</b>",
        "",
    ]

    keyboard = []

    for connected_bot in bots:
        status = (
            "✅ активен"
            if connected_bot.active
            else "❌ отключён"
        )

        text.append(
            f"• @{escape(connected_bot.username)} "
            f"— {status}"
        )

        keyboard.append([
            InlineKeyboardButton(
                text=f"@{connected_bot.username}",
                callback_data=(
                    f"op:bot_view:{connected_bot.id}"
                ),
            )
        ])

    if not bots:
        text.append(
            "Подключённых ботов пока нет."
        )

    keyboard.append([
        InlineKeyboardButton(
            text="Добавить бота",
            callback_data="op:bot_add",
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="Назад",
            callback_data="op:add_bot",
        )
    ])

    await safe_edit(
        callback,
        "\n".join(text),
        InlineKeyboardMarkup(
            inline_keyboard=keyboard
        ),
    )

    await callback.answer()


async def render_bot(
    callback: CallbackQuery,
    row_id: int,
):
    async with async_session() as session:
        connected_bot = await session.scalar(
            select(OPBotToken).where(
                OPBotToken.id == row_id,
                OPBotToken.owner_id
                == callback.from_user.id,
            )
        )

    if connected_bot is None:
        return await callback.answer(
            "Бот не найден.",
            show_alert=True,
        )

    await safe_edit(
        callback,
        "<b>Подключённый бот</b>\n\n"

        f"Username: "
        f"<b>@{escape(connected_bot.username)}</b>\n"

        f"ID: "
        f"<code>{connected_bot.bot_id}</code>\n"

        f"Статус: "
        f"<b>{'активен' if connected_bot.active else 'отключён'}</b>\n\n"

        "Токен хранится в зашифрованном виде. "
        "Polling не запускается.",
        bot_manage_keyboard(
            row_id=connected_bot.id,
            active=connected_bot.active,
        ),
    )


@router.callback_query(
    F.data.startswith("op:bot_view:")
)
async def view_bot(
    callback: CallbackQuery,
):
    try:
        row_id = int(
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

    await render_bot(
        callback,
        row_id,
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:bot_toggle:")
)
async def toggle_bot(
    callback: CallbackQuery,
):
    try:
        row_id = int(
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
        connected_bot = await session.scalar(
            select(OPBotToken)
            .where(
                OPBotToken.id == row_id,
                OPBotToken.owner_id
                == callback.from_user.id,
            )
            .with_for_update()
        )

        if connected_bot is None:
            return await callback.answer(
                "Бот не найден.",
                show_alert=True,
            )

        connected_bot.active = (
            not connected_bot.active
        )

        await session.commit()

    await callback.answer(
        "Статус изменён.",
        show_alert=True,
    )

    await render_bot(
        callback,
        row_id,
    )


@router.callback_query(
    F.data.startswith("op:bot_delete_ask:")
)
async def delete_bot_ask(
    callback: CallbackQuery,
):
    try:
        row_id = int(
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

    await safe_edit(
        callback,
        "<b>Удалить подключённого бота?</b>",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Да, удалить",
                        callback_data=(
                            f"op:bot_delete:{row_id}"
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Назад",
                        callback_data=(
                            f"op:bot_view:{row_id}"
                        ),
                    )
                ],
            ]
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:bot_delete:")
)
async def delete_bot(
    callback: CallbackQuery,
):
    try:
        row_id = int(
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
        connected_bot = await session.scalar(
            select(OPBotToken)
            .where(
                OPBotToken.id == row_id,
                OPBotToken.owner_id
                == callback.from_user.id,
            )
            .with_for_update()
        )

        if connected_bot is None:
            return await callback.answer(
                "Бот не найден.",
                show_alert=True,
            )

        await session.delete(
            connected_bot
        )

        await session.commit()

    await callback.answer(
        "Бот удалён.",
        show_alert=True,
    )

    await bot_list(
        callback
    )