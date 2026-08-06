from __future__ import annotations

import asyncio
import re
from datetime import timezone
from html import escape
from app.utils import emoji
from aiogram import Bot, F, Router
from aiogram.enums import (
    ChatMemberStatus,
    ChatType,
)
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import (
    Command,
    CommandObject,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import (
    State,
    StatesGroup,
)
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from sqlalchemy import func, select

from app.database.db import async_session
from app.database.op_models import (
    OPBotToken,
    OPExpirationNotification,
    OPGroup,
    OPSource,
    OPSourceMember,
    OPUserCounter,
)

from app.services.op_service import (
    bot_has_required_group_rights,
    bot_is_admin,
    delete_message_later,
    get_missing_sources,
    mute_user,
    unmute_user,
    normalize_username,
    parse_duration,
    user_is_whitelisted,
    utcnow,
)


router = Router(
    name="mandatory_subscription"
)


REQUEST_GROUP_ID = 6501

MAX_SOURCES = 8
GROUPS_PER_PAGE = 5

SOURCE_PUBLIC = "public"
SOURCE_PRIVATE = "private"
SOURCE_INVITE = "invite"
SOURCE_BOT = "bot"


class OPState(StatesGroup):
    waiting_group = State()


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


def normalize_link(
    value: str | None,
) -> str | None:
    if not value:
        return None

    value = value.strip()

    if value.startswith("t.me/"):
        return f"https://{value}"

    if value.startswith("http://t.me/"):
        return value.replace(
            "http://",
            "https://",
            1,
        )

    if value.startswith("https://t.me/"):
        return value

    return None


def is_telegram_link(
    value: str,
) -> bool:
    return normalize_link(value) is not None


def format_expiration(
    source: OPSource,
) -> str:
    if source.expires_at is None:
        return "♾️"

    expires_at = source.expires_at

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(
            tzinfo=timezone.utc
        )

    return expires_at.strftime(
        "%Y-%m-%d %H:%M UTC"
    )


async def get_group(
    group_id: int,
) -> OPGroup | None:
    async with async_session() as session:
        return await session.scalar(
            select(OPGroup).where(
                OPGroup.id == group_id
            )
        )


async def get_active_sources(
    group_id: int,
) -> list[OPSource]:
    async with async_session() as session:
        result = await session.execute(
            select(OPSource)
            .where(
                OPSource.group_id == group_id,
                OPSource.active.is_(True),
            )
            .order_by(
                OPSource.id.asc()
            )
        )

        return result.scalars().all()


async def user_can_manage_op(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id,
        )

    except Exception:
        return False

    if member.status == ChatMemberStatus.CREATOR:
        return True

    if member.status != ChatMemberStatus.ADMINISTRATOR:
        return False

    return bool(
        getattr(
            member,
            "can_pin_messages",
            False,
        )
    )


async def user_is_any_admin(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id,
        )

        return member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
        }

    except Exception:
        return False


def op_main_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Управление группой",
                    icon_custom_emoji_id="5904248647972820334",
                    callback_data="op:groups:0",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Управление командами",
                    icon_custom_emoji_id="6042098561095570207",
                    callback_data="op:commands:public",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Добавить бота",
                    icon_custom_emoji_id="5983580310292402968",
                    callback_data="op:add_bot",
                )
            ],
        ]
    )


def group_picker_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="Выбрать группу",
                    request_chat=KeyboardButtonRequestChat(
                        request_id=REQUEST_GROUP_ID,
                        chat_is_channel=False,
                        bot_is_member=True,
                    ),
                )
            ],
            [
                KeyboardButton(
                    text="Отмена"
                )
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def groups_keyboard(
    groups: list[OPGroup],
    page: int,
    total_pages: int,
):
    keyboard = []

    for group in groups:
        keyboard.append([
            InlineKeyboardButton(
                text=group.title[:48],
                callback_data=f"op:group:{group.id}",
            )
        ])

    previous_page = max(
        page - 1,
        0,
    )

    next_page = min(
        page + 1,
        max(total_pages - 1, 0),
    )

    keyboard.append([
        InlineKeyboardButton(
            text=" ",
            icon_custom_emoji_id="6039539366177541657",
            callback_data=f"op:groups:{previous_page}",
        ),
        InlineKeyboardButton(
            text=f"{page + 1}/{max(total_pages, 1)}",
            callback_data="op:none",
        ),
        InlineKeyboardButton(
            text=" ",
            icon_custom_emoji_id="6037622221625626773",
            callback_data=f"op:groups:{next_page}",
        ),
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="Добавить группу",
            icon_custom_emoji_id="5318863168376709909",
            style="primary",
            callback_data="op:add_group",
        )
    ])

    keyboard.append([
        InlineKeyboardButton(
            text="Назад",
            icon_custom_emoji_id="5141271519137105905",
            callback_data="op:menu",
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


def group_manage_keyboard(
    group_id: int,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Активные ОП",
                    icon_custom_emoji_id="5796205953913196373",
                    callback_data=f"op:active:{group_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Настройки",
                    icon_custom_emoji_id="5309974037772928528",
                    callback_data=f"op:settings:{group_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Добавить проверку подписки",
                    icon_custom_emoji_id="5318863168376709909",
                    callback_data=f"op:add_help:{group_id}",
                )
            ],
          #  [
          #      InlineKeyboardButton(
          #          text="Premium-функции",
          #          callback_data=f"op:premium:{group_id}",
          #     )
          #  ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    icon_custom_emoji_id="5141271519137105905",
                    callback_data="op:groups:0",
                )
            ],
        ]
    )


def commands_keyboard(
    selected: str,
):
    def title(
        value: str,
        text: str,
    ) -> str:
        if value == selected:
            return f"✅ {text}"

        return text

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=title(
                        SOURCE_PUBLIC,
                        "Публичные каналы / чаты",
                    ),
                    callback_data="op:commands:public",
                )
            ],
            [
                InlineKeyboardButton(
                    text=title(
                        SOURCE_PRIVATE,
                        "Приватные каналы / чаты",
                    ),
                    callback_data="op:commands:private",
                )
            ],
            [
                InlineKeyboardButton(
                    text=title(
                        SOURCE_INVITE,
                        "ОП на пригласительную ссылку",
                    ),
                    callback_data="op:commands:invite",
                )
            ],
            [
                InlineKeyboardButton(
                    text=title(
                        SOURCE_BOT,
                        "ОП на бота",
                    ),
                    callback_data="op:commands:bot",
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


def get_commands_text(
    source_type: str,
) -> str:
    if source_type == SOURCE_PUBLIC:
        return (
            "<b>Публичные каналы / чаты</b>\n\n"

            "<code>/setup &lt;@username&gt; [лимит]</code>\n\n"

            "<b>Примеры:</b>\n"
            "<code>/setup @username</code> — без ограничений\n"
            "<code>/setup @username 1d</code> — отключится через 24 ч\n\n"

            "<b>Формат времени:</b>\n"
            "<code>30s · 15m · 2h · 1d</code>\n\n"

            "<b>🛑 Отключение ОП</b>\n"
            "<code>/unsetup @username</code>\n"
            "<code>/unsetup</code>\n\n"

            "<code>/status</code> — активные ОП\n\n"

            "Помощь: @pr_support_stars"
        )

    if source_type == SOURCE_PRIVATE:
        return (
            "<b>Приватные каналы / чаты</b>\n\n"

            "<b>📋 Как узнать ID</b>\n"
            "Напишите в этом меню → выберите канал/группу → "
            "скопируйте ID.\n\n"

            "<b>⚙️ Запуск ОП</b>\n"
            "Формат:\n"
            "<code>/setup &lt;ID&gt; &lt;ссылка&gt; [лимит]</code>\n\n"

            "<b>Примеры запуска:</b>\n"
            "<code>/setup -100199452 https://t.me/+abc123</code>\n"
            "Без ограничений.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 1d</code>\n"
            "Отключится через указанный период.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 100</code>\n"
            "ОП отключится при достижении лимита 100 активных подписчиков.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 +100</code>\n"
            "ОП отключится после 100 присоединений по ссылке.\n"
            "<code>+</code> перед числом — отписки не уменьшают счётчик.\n\n"

            "<b>⏱ Время:</b> "
            "<code>30s · 15m · 2h · 1d</code>\n\n"

            "<b>🛑 Отключение:</b>\n"
            "<code>/unsetup &lt;ID&gt;</code> — отключить конкретный ОП\n"
            "<code>/unsetup</code> — отключить все ОП\n"
            "Или через меню «Активные ОП».\n\n"

            "Помощь: @pr_support_stars"
        )

    if source_type == SOURCE_INVITE:
        return (
            "<b>ОП на пригласительную ссылку</b>\n\n"

            "<b>📋 Как узнать ID</b>\n"
            "Напишите в этом меню → выберите канал/группу → "
            "скопируйте ID.\n\n"

            "<b>⚙️ Запуск ОП</b>\n"
            "Формат:\n"
            "<code>/setup &lt;ID&gt; &lt;ссылка&gt; [лимит]</code>\n\n"

            "<b>Примеры запуска:</b>\n"
            "<code>/setup -100199452 https://t.me/+abc123</code>\n"
            "Без ограничений.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 1d</code>\n"
            "Отключится через указанный период.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 100</code>\n"
            "ОП отключится при достижении лимита 100 активных подписчиков.\n\n"

            "<code>/setup -100199452 https://t.me/+abc123 +100</code>\n"
            "ОП отключится после 100 присоединений по ссылке.\n"
            "<code>+</code> перед числом — отписки не уменьшают счётчик.\n\n"

            "<b>⏱ Время:</b> "
            "<code>30s · 15m · 2h · 1d</code>\n\n"

            "<b>🛑 Отключение:</b>\n"
            "<code>/unsetup &lt;ID&gt;</code> — отключить конкретный ОП\n"
            "<code>/unsetup</code> — отключить все ОП\n"
            "Или через меню «Активные ОП».\n\n"

            "Помощь: @pr_support_stars"
        )

    return (
        "<b>ОП на бота через переходник</b>\n\n"

        "Бот должен быть добавлен через раздел "
        "«Добавить бота». API-токен используется "
        "только для подтверждения владельца и "
        "хранится в зашифрованном виде.\n\n"

        "<code>/setup_bot "
        "&lt;@username или ID&gt; [лимит]</code>\n\n"

        "<b>Примеры:</b>\n"
        "<code>/setup_bot @gram_piarbot</code>\n"
        "<code>/setup_bot @gram_piarbot 7d</code>\n\n"

        "Пользователь сначала открывает переходник "
        "в PR STARS, после чего получает кнопку "
        "перехода в указанный бот.\n\n"

        "Формат времени: "
        "<code>30s · 15m · 2h · 1d</code>\n\n"

        "Помощь: @pr_support_stars"
    )


def missing_sources_keyboard(
    sources: list[OPSource],
    main_bot_username: str,
) -> InlineKeyboardMarkup | None:
    buttons = []

    for number, source in enumerate(
        sources[:MAX_SOURCES],
        start=1,
    ):
        if source.source_type == SOURCE_BOT:
            link = (
                f"https://t.me/{main_bot_username}"
                f"?start=op_verify_{source.id}"
            )

            text = f"Запустить бота {number}"

        else:
            link = normalize_link(
                source.invite_link
            )

            if (
                not link
                and source.username
            ):
                link = (
                    "https://t.me/"
                    f"{source.username.lstrip('@')}"
                )

            if not link:
                continue

            text = f"Подписаться {number}"

        buttons.append(
            InlineKeyboardButton(
                text=text,
                url=link,
            )
        )

    if not buttons:
        return None

    keyboard = []

    for index in range(
        0,
        len(buttons),
        2,
    ):
        keyboard.append(
            buttons[index:index + 2]
        )

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


def bot_admin_button(
    bot_username: str,
    group_chat_id: int,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Добавить в администраторы",
                    url=(
                        f"https://t.me/{bot_username}"
                        f"?startgroup=true"
                        f"&admin=delete_messages"
                        f"+invite_users"
                        f"+restrict_members"
                    ),
                )
            ]
        ]
    )


def source_admin_button(
    bot_username: str,
    source_chat_type: ChatType,
):
    if source_chat_type == ChatType.CHANNEL:
        url = (
            f"https://t.me/{bot_username}"
            f"?startchannel=true"
            f"&admin=invite_users"
        )

    else:
        url = (
            f"https://t.me/{bot_username}"
            f"?startgroup=true"
            f"&admin=invite_users"
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Добавить в администраторы",
                    url=url,
                )
            ]
        ]
    )


async def source_has_required_rights(
    bot: Bot,
    source_chat_id: int,
) -> bool:
    try:
        bot_info = await bot.get_me()

        member = await bot.get_chat_member(
            chat_id=source_chat_id,
            user_id=bot_info.id,
        )

        if member.status == ChatMemberStatus.CREATOR:
            return True

        if member.status != ChatMemberStatus.ADMINISTRATOR:
            return False

        return bool(
            getattr(
                member,
                "can_invite_users",
                False,
            )
        )

    except Exception:
        return False


async def send_source_rights_error(
    message: Message,
    bot: Bot,
    source_chat,
):
    bot_info = await bot.get_me()

    current_title = escape(
        message.chat.title
        or str(message.chat.id)
    )

    source_title = escape(
        source_chat.title
        or str(source_chat.id)
    )

    await message.reply(
        f"{emoji.s34}<b> Не удалось настроить ОП</b>\n\n"

        f" У PR STARS недостаточно прав "
        f"администратора в <b>{current_title}</b> "
        f"или в <b>{source_title}</b>.\n\n"

        " Добавьте PR STARS в администраторы "
        "подключаемого канала или чата и выдайте право "
        "«Пригласительные ссылки».\n\n"

        "После изменения прав повторите команду.",
        parse_mode="HTML",
        reply_markup=source_admin_button(
            bot_username=bot_info.username,
            source_chat_type=source_chat.type,
        ),
    )


async def send_bot_rights_error(
    message: Message,
    bot: Bot,
):
    bot_info = await bot.get_me()

    await message.reply(
        f"<b>{emoji.s34} Не удалось настроить ОП</b>\n\n"

        f" У PR STARS недостаточно прав администратора "
        f"в <b>{escape(message.chat.title or str(message.chat.id))}</b>.\n\n"

        " Предоставьте боту права администратора:\n"
        "• удаление сообщений;\n"
        "• пригласительные ссылки;\n"
        "• приглашение пользователей;\n"
        "• блокировка пользователей.\n\n"

        "После изменения прав отправьте "
        "<code>/reload</code> и повторите команду.",
        parse_mode="HTML",
        reply_markup=bot_admin_button(
            bot_username=bot_info.username,
            group_chat_id=message.chat.id,
        ),
    )


def invalid_setup_text() -> str:
    return (
        f"<b>{emoji.s34} Неверный формат команды</b>\n\n"

        " Примеры:\n"

        "<code>/setup @channel</code> — канал/группа\n"

        "<code>/setup @channel 7d</code> — "
        "с ограничением времени\n"

        "<code>/setup https://t.me/channel</code> — "
        "по публичной ссылке\n"

        "<code>/setup -1001234567890 "
        "https://t.me/+invite</code> — "
        "по приватной ссылке\n"

        "<code>/setup_bot @botname</code> — бот"
    )


@router.message(
    F.text.in_({
        "ОП",
        "ОП(Проверка подписки)",
    })
)
async def op_entry(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        f"<b>{emoji.s34} PR STARS</b>\n\n"

        "Настройте проверку подписки в вашем чате — "
        "бот автоматически проверит, подписаны ли "
        "пользователи на ваши каналы, чаты или ботов, "
        "прежде чем разрешить им писать.",
        parse_mode="HTML",
        reply_markup=op_main_keyboard(),
    )


@router.callback_query(
    F.data == "op:menu"
)
async def op_menu(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    await safe_edit(
        callback,
        f"{emoji.s34}<b> PR STARS</b>\n\n"

        "Настройте проверку подписки в вашем чате — "
        "бот автоматически проверит, подписаны ли "
        "пользователи на ваши каналы, чаты или ботов, "
        "прежде чем разрешить им писать.",
        op_main_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:commands:")
)
async def commands_menu(
    callback: CallbackQuery,
):
    source_type = callback.data.rsplit(
        ":",
        1,
    )[1]

    if source_type not in {
        SOURCE_PUBLIC,
        SOURCE_PRIVATE,
        SOURCE_INVITE,
        SOURCE_BOT,
    }:
        source_type = SOURCE_PUBLIC

    await safe_edit(
        callback,
        get_commands_text(source_type),
        commands_keyboard(source_type),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:groups:")
)
async def groups_menu(
    callback: CallbackQuery,
):
    try:
        page = int(
            callback.data.rsplit(
                ":",
                1,
            )[1]
        )
    except ValueError:
        page = 0

    page = max(
        page,
        0,
    )

    async with async_session() as session:
        groups = (
            await session.execute(
                select(OPGroup)
                .where(
                    OPGroup.owner_id
                    == callback.from_user.id
                )
                .order_by(
                    OPGroup.id.desc()
                )
            )
        ).scalars().all()

    total_pages = max(
        (
            len(groups)
            + GROUPS_PER_PAGE
            - 1
        )
        // GROUPS_PER_PAGE,
        1,
    )

    page = min(
        page,
        total_pages - 1,
    )

    start = page * GROUPS_PER_PAGE
    end = start + GROUPS_PER_PAGE

    await safe_edit(
        callback,
        "<b>Управление группами:</b>\n\n"

        f"{emoji.s34} Выберите группу, чтобы перейти "
        "к её настройке.\n\n"

        "Если группа не отображается — "
        "отправьте <code>/reload</code> в группе.",
        groups_keyboard(
            groups[start:end],
            page,
            total_pages,
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data == "op:add_group"
)
async def add_group(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.set_state(
        OPState.waiting_group
    )

    await callback.message.answer(
        f"{emoji.s34}Выберите группу, в которой вы являетесь "
        "администратором с правом закрепления сообщений.",
        reply_markup=group_picker_keyboard(),
    )

    await callback.answer()


@router.message(
    OPState.waiting_group,
    F.chat_shared,
)
async def receive_group(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    shared = message.chat_shared

    if shared.request_id != REQUEST_GROUP_ID:
        return

    if not await user_can_manage_op(
        bot=bot,
        chat_id=shared.chat_id,
        user_id=message.from_user.id,
    ):
        return await message.answer(
            f"{emoji.s34} У вас нет права закрепления сообщений "
            "в этой группе.",
            reply_markup=ReplyKeyboardRemove(),
        )

    chat = await bot.get_chat(
        shared.chat_id
    )

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == shared.chat_id
            )
        )

        if group is None:
            group = OPGroup(
                chat_id=shared.chat_id,
                title=(
                    chat.title
                    or str(shared.chat_id)
                ),
                username=chat.username,
                owner_id=message.from_user.id,
                bot_is_admin=await bot_is_admin(
                    bot,
                    shared.chat_id,
                ),
            )

            session.add(group)

        else:
            group.title = (
                chat.title
                or str(shared.chat_id)
            )

            group.username = chat.username

            group.owner_id = (
                message.from_user.id
            )

            group.bot_is_admin = (
                await bot_is_admin(
                    bot,
                    shared.chat_id,
                )
            )

        await session.commit()

    await state.clear()

    await message.answer(
        f"{emoji.s34} Группа добавлена.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(
    Command("reload")
)
async def reload_group(
    message: Message,
    bot: Bot,
):
    if message.chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return

    if not await user_can_manage_op(
        bot=bot,
        chat_id=message.chat.id,
        user_id=message.from_user.id,
    ):
        return await message.reply(
            "Команда доступна администратору "
            "с правом закрепления сообщений."
        )

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == message.chat.id
            )
        )

        if group is None:
            group = OPGroup(
                chat_id=message.chat.id,
                title=(
                    message.chat.title
                    or str(message.chat.id)
                ),
                username=message.chat.username,
                owner_id=message.from_user.id,
                bot_is_admin=await bot_is_admin(
                    bot,
                    message.chat.id,
                ),
            )

            session.add(group)

        else:
            group.title = (
                message.chat.title
                or str(message.chat.id)
            )

            group.username = (
                message.chat.username
            )

            group.owner_id = (
                message.from_user.id
            )

            group.bot_is_admin = (
                await bot_is_admin(
                    bot,
                    message.chat.id,
                )
            )

        await session.commit()

    await message.reply(
        f"{emoji.s34} Группа и права обновлены."
    )


@router.callback_query(
    F.data.startswith("op:group:")
)
async def group_menu(
    callback: CallbackQuery,
    bot: Bot,
):
    group_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    group = await get_group(
        group_id
    )

    if group is None:
        return await callback.answer(
            "Группа не найдена.",
            show_alert=True,
        )

    if not await user_can_manage_op(
        bot=bot,
        chat_id=group.chat_id,
        user_id=callback.from_user.id,
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    await safe_edit(
        callback,
        f"<b>{emoji.s34} Обязательная подписка</b>\n\n"

        f"<b> {escape(group.title)}</b>",
        group_manage_keyboard(group.id),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:add_help:")
)
async def add_help(
    callback: CallbackQuery,
):
    group_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    await safe_edit(
        callback,
        invalid_setup_text(),
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Назад",
                        icon_custom_emoji_id="5141271519137105905",
                        callback_data=f"op:group:{group_id}",
                    )
                ]
            ]
        ),
    )

    await callback.answer()


@router.message(
    Command("setup")
)
async def setup_source(
    message: Message,
    command: CommandObject,
    bot: Bot,
):
    if message.chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return

    if not await user_can_manage_op(
        bot,
        message.chat.id,
        message.from_user.id,
    ):
        return await message.reply(
            f"{emoji.s34}Недостаточно прав."
        )

    if not await bot_has_required_group_rights(
        bot,
        message.chat.id,
    ):
        return await send_bot_rights_error(
            message,
            bot,
        )

    arguments = (
        command.args or ""
    ).split()

    if not arguments:
        return await message.reply(
            invalid_setup_text(),
            parse_mode="HTML",
        )

    target = arguments[0]

    source_chat_id = None
    source_type = SOURCE_PUBLIC
    source_key = None
    username = None
    title = None
    invite_link = None
    limit_value = None

    # /setup https://t.me/username [лимит]
    if is_telegram_link(target):
        link = normalize_link(target)

        path = link.split(
            "t.me/",
            1,
        )[1]

        if path.startswith("+"):
            return await message.reply(
                f"{emoji.s34}Для приватной ссылки укажите ID:\n\n"

                "<code>/setup -1001234567890 "
                "https://t.me/+invite</code>",
                parse_mode="HTML",
            )

        username = normalize_username(
            path.split("?", 1)[0]
        )

        try:
            chat = await bot.get_chat(
                username
            )
        except Exception:
            return await message.reply(
                f"{emoji.s34} Бот не видит этот канал или чат."
            )

        if not await source_has_required_rights(
            bot,
            chat.id,
        ):
            return await send_source_rights_error(
                message,
                bot,
                chat,
            )

        source_chat_id = chat.id
        source_key = username.lower()
        title = chat.title or username
        invite_link = link

        if len(arguments) >= 2:
            limit_value = arguments[1]

    elif target.startswith("@"):
        username = normalize_username(
            target
        )

        try:
            chat = await bot.get_chat(
                username
            )
        except Exception:
            return await message.reply(
                f"{emoji.s34} Бот не видит этот канал или чат."
            )

        if not await source_has_required_rights(
            bot,
            chat.id,
        ):
            return await send_source_rights_error(
                message,
                bot,
                chat,
            )

        source_chat_id = chat.id
        source_key = username.lower()
        title = chat.title or username

        invite_link = (
            f"https://t.me/"
            f"{username.lstrip('@')}"
        )

        if len(arguments) >= 2:
            limit_value = arguments[1]

    else:
        try:
            source_chat_id = int(
                target
            )
        except ValueError:
            return await message.reply(
                invalid_setup_text(),
                parse_mode="HTML",
            )

        source_key = str(
            source_chat_id
        )

        source_type = SOURCE_PRIVATE

        try:
            chat = await bot.get_chat(
                source_chat_id
            )
        except Exception:
            return await message.reply(
                f"{emoji.s34} Бот не видит указанный канал или чат."
            )

        if not await source_has_required_rights(
            bot,
            chat.id,
        ):
            return await send_source_rights_error(
                message,
                bot,
                chat,
            )

        title = (
            chat.title
            or str(source_chat_id)
        )

        if len(arguments) < 2:
            return await message.reply(
                f"<b>{emoji.s34} Для ID обязательно укажите ссылку.</b>\n\n"
                "Правильный формат:\n"
                "<code>/setup -1001234567890 "
                "https://t.me/+invite</code>",
                parse_mode="HTML",
            )

        if not is_telegram_link(
            arguments[1]
        ):
            return await message.reply(
                f"<b>{emoji.s34} После ID должна быть Telegram-ссылка.</b>\n\n"
                "Правильный формат:\n"
                "<code>/setup -1001234567890 "
                "https://t.me/+invite</code>",
                parse_mode="HTML",
            )

        invite_link = normalize_link(
            arguments[1]
        )

        source_type = SOURCE_INVITE

        if len(arguments) >= 3:
            limit_value = arguments[2]

    expires_at = None
    active_limit = None
    join_limit = None

    if limit_value:
        duration = parse_duration(
            limit_value
        )

        if duration is not None:
            expires_at = utcnow() + duration

        elif (
            limit_value.startswith("+")
            and limit_value[1:].isdigit()
        ):
            join_limit = int(
                limit_value[1:]
            )

        elif limit_value.isdigit():
            active_limit = int(
                limit_value
            )

        else:
            return await message.reply(
                invalid_setup_text(),
                parse_mode="HTML",
            )

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == message.chat.id
            )
        )

        if group is None:
            return await message.reply(
                f"{emoji.s34}Сначала отправьте /reload."
            )

        existing = await session.scalar(
            select(OPSource).where(
                OPSource.group_id == group.id,
                OPSource.source_key == source_key,
            )
        )

        if existing is None:
            count = await session.scalar(
                select(
                    func.count(OPSource.id)
                ).where(
                    OPSource.group_id == group.id,
                    OPSource.active.is_(True),
                )
            )

            if (
                count or 0
            ) >= MAX_SOURCES:
                return await message.reply(
                    f"{emoji.s34}Можно добавить максимум 8 ОП."
                )

            source = OPSource(
                group_id=group.id,
                source_type=source_type,
                source_key=source_key,
                source_chat_id=source_chat_id,
                username=username,
                title=title,
                invite_link=invite_link,
                active=True,
                expires_at=expires_at,
                active_limit=active_limit,
                join_limit=join_limit,
                joined_count=0,
                created_by=message.from_user.id,
            )

            session.add(
                source
            )

        else:
            existing.source_type = source_type
            existing.source_chat_id = source_chat_id
            existing.username = username
            existing.title = title
            existing.invite_link = invite_link
            existing.expires_at = expires_at
            existing.active_limit = active_limit
            existing.join_limit = join_limit
            existing.joined_count = 0
            existing.active = True

            old_members = (
                await session.execute(
                    select(OPSourceMember).where(
                        OPSourceMember.source_id
                        == existing.id
                    )
                )
            ).scalars().all()

            for old_member in old_members:
                await session.delete(
                    old_member
                )

        await session.commit()

    configured_source = (
        existing
        if existing is not None
        else source
    )

    limit_description = (
        f"Присоединения: 0/{join_limit}"
        if join_limit is not None
        else (
            f"Активные подписчики: 0/{active_limit}"
            if active_limit is not None
            else "Без ограничения по количеству"
        )
    )

    await message.reply(
        f"{emoji.s34} ОП для "
        f"<b>{escape(username or title)}</b> активирована\n\n"

        f"{emoji.s35} Лимит: "
        f"<b>{limit_description}</b>\n"

        f"{emoji.s36} Срок действия: "
        f"<b>{'бессрочно' if expires_at is None else expires_at.strftime('%Y-%m-%d %H:%M UTC')}</b>",
        parse_mode="HTML",
    )


@router.message(
    Command("setup_bot")
)
async def setup_bot_source(
    message: Message,
    command: CommandObject,
    bot: Bot,
):
    if message.chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return

    if not await user_can_manage_op(
        bot,
        message.chat.id,
        message.from_user.id,
    ):
        return await message.reply(
            "Недостаточно прав."
        )

    if not await bot_has_required_group_rights(
        bot,
        message.chat.id,
    ):
        return await send_bot_rights_error(
            message,
            bot,
        )

    arguments = (
        command.args or ""
    ).split()

    if not arguments:
        return await message.reply(
            invalid_setup_text(),
            parse_mode="HTML",
        )

    target = arguments[0].strip()

    if target.startswith("@"):
        normalized_username = normalize_username(
            target
        )

        clean_username = (
            normalized_username
            .lstrip("@")
        )

        if not re.fullmatch(
            r"[A-Za-z0-9_]{5,32}",
            clean_username,
        ):
            return await message.reply(
                f"{emoji.s34} Неверный username бота.",
                parse_mode="HTML",
            )

    else:
        clean_username = None

    async with async_session() as session:
        if clean_username is not None:
            connected_bot = await session.scalar(
                select(OPBotToken).where(
                    func.lower(
                        OPBotToken.username
                    )
                    == clean_username.lower(),

                    OPBotToken.active.is_(True),
                )
            )

        else:
            try:
                bot_id = int(
                    target
                )

            except ValueError:
                return await message.reply(
                    invalid_setup_text(),
                    parse_mode="HTML",
                )

            connected_bot = await session.scalar(
                select(OPBotToken).where(
                    OPBotToken.bot_id == bot_id,
                    OPBotToken.active.is_(True),
                )
            )

        if connected_bot is None:
            return await message.reply(
                f"{emoji.s34} Этот бот не подключён.\n\n"
                "Сначала владелец должен добавить API-токен "
                "через раздел «Добавить бота»."
            )

        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id
                == message.chat.id
            )
        )

        if group is None:
            return await message.reply(
                f"{emoji.s34}Сначала отправьте /reload."
            )

        expires_at = None

        if len(arguments) >= 2:
            duration = parse_duration(
                arguments[1]
            )

            if duration is None:
                return await message.reply(
                    invalid_setup_text(),
                    parse_mode="HTML",
                )

            expires_at = (
                utcnow()
                + duration
            )

        source_key = (
            f"bot:{connected_bot.bot_id}"
        )

        source = await session.scalar(
            select(OPSource).where(
                OPSource.group_id
                == group.id,

                OPSource.source_key
                == source_key,
            )
        )

        if source is None:
            count = await session.scalar(
                select(
                    func.count(OPSource.id)
                ).where(
                    OPSource.group_id
                    == group.id,

                    OPSource.active.is_(True),
                )
            )

            if (
                count or 0
            ) >= MAX_SOURCES:
                return await message.reply(
                    f"{emoji.s34}Можно добавить максимум 8 ОП."
                )

            source = OPSource(
                group_id=group.id,
                source_type=SOURCE_BOT,
                source_key=source_key,
                source_chat_id=None,
                connected_bot_id=(
                    connected_bot.bot_id
                ),
                username=(
                    f"@{connected_bot.username}"
                ),
                title=connected_bot.username,
                invite_link=(
                    f"https://t.me/"
                    f"{connected_bot.username}"
                ),
                active=True,
                expires_at=expires_at,
                created_by=message.from_user.id,
            )

            session.add(
                source
            )

        else:
            source.source_type = SOURCE_BOT
            source.source_chat_id = None
            source.connected_bot_id = (
                connected_bot.bot_id
            )
            source.username = (
                f"@{connected_bot.username}"
            )
            source.title = (
                connected_bot.username
            )
            source.invite_link = (
                f"https://t.me/"
                f"{connected_bot.username}"
            )
            source.expires_at = expires_at
            source.active = True

        await session.commit()

    await message.reply(
        f"{emoji.s34} ОП-переходник на бота "
        f"<b>@{escape(connected_bot.username)}</b> "
        f"активирован\n\n"

        "API-токен сохранён в системе, но polling "
        "этого бота не запускается.\n\n"

        "Пользователь сначала откроет переходник "
        "в PR STARS, затем получит кнопку перехода "
        "в указанный бот.\n\n"

        f"{emoji.s36} Срок действия: "
        f"<b>{'бессрочно' if expires_at is None else expires_at.strftime('%Y-%m-%d %H:%M UTC')}</b>",
        parse_mode="HTML",
    )


async def callback_user_can_manage_group(
    callback: CallbackQuery,
    group_id: int,
    bot: Bot,
) -> bool:
    group = await get_group(
        group_id
    )

    if group is None:
        await callback.answer(
            f"{emoji.s34}Группа не найдена.",
            show_alert=True,
        )
        return False

    if not await user_can_manage_op(
        bot=bot,
        chat_id=group.chat_id,
        user_id=callback.from_user.id,
    ):
        await callback.answer(
            f"{emoji.s34}Эти кнопки доступны только администраторам.",
            show_alert=True,
        )
        return False

    return True


def member_is_active(
    member,
) -> bool:
    if member.status in {
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.MEMBER,
    }:
        return True

    if (
        member.status
        == ChatMemberStatus.RESTRICTED
    ):
        return bool(
            getattr(
                member,
                "is_member",
                False,
            )
        )

    return False


def source_limit_text(
    source: OPSource,
    active_count: int | None = None,
) -> str:
    if source.join_limit is not None:
        return (
            f"Присоединения: "
            f"{source.joined_count}/"
            f"{source.join_limit}"
        )

    if source.active_limit is not None:
        current = (
            active_count
            if active_count is not None
            else 0
        )

        return (
            f"Активные подписчики: "
            f"{current}/"
            f"{source.active_limit}"
        )

    return f"{emoji.s34}Без ограничения по количеству"


async def count_active_source_members(
    session,
    source_id: int,
) -> int:
    value = await session.scalar(
        select(
            func.count(
                OPSourceMember.id
            )
        ).where(
            OPSourceMember.source_id
            == source_id,

            OPSourceMember.is_active.is_(
                True
            ),
        )
    )

    return int(
        value or 0
    )


async def notify_source_limit_reached(
    bot: Bot,
    source: OPSource,
    group: OPGroup | None,
    limit_text: str,
):
    if group is None:
        return

    text = (
        f"<b>{emoji.s34} Лимит ОП достигнут</b>\n\n"
        f"Группа: <b>{escape(group.title)}</b>\n"
        f"Ресурс: <b>{escape(source.title)}</b>\n"
        f"Лимит: <b>{escape(limit_text)}</b>\n\n"
        "Обязательная подписка автоматически отключена."
    )

    try:
        await bot.send_message(
            chat_id=group.owner_id,
            text=text,
            parse_mode="HTML",
        )

    except Exception:
        pass


@router.chat_member()
async def track_op_source_members(
    event: ChatMemberUpdated,
    bot: Bot,
):
    user = event.new_chat_member.user

    if user.is_bot:
        return

    was_active = member_is_active(
        event.old_chat_member
    )

    is_active = member_is_active(
        event.new_chat_member
    )

    if was_active == is_active:
        return

    notifications: list[
        tuple[OPSource, OPGroup | None, str]
    ] = []

    async with async_session() as session:
        sources = (
            await session.execute(
                select(OPSource)
                .where(
                    OPSource.source_chat_id
                    == event.chat.id,

                    OPSource.active.is_(True),
                )
                .with_for_update()
            )
        ).scalars().all()

        if not sources:
            return

        for source in sources:
            member_row = await session.scalar(
                select(OPSourceMember)
                .where(
                    OPSourceMember.source_id
                    == source.id,

                    OPSourceMember.user_id
                    == user.id,
                )
                .with_for_update()
            )

            if is_active:
                first_unique_join = False

                if member_row is None:
                    member_row = OPSourceMember(
                        source_id=source.id,
                        user_id=user.id,
                        is_active=True,
                        ever_joined=True,
                    )

                    session.add(
                        member_row
                    )

                    first_unique_join = True

                else:
                    member_row.is_active = True

                    if not member_row.ever_joined:
                        member_row.ever_joined = True
                        first_unique_join = True

                if first_unique_join:
                    source.joined_count += 1

            else:
                if member_row is not None:
                    member_row.is_active = False

            await session.flush()

            active_count = (
                await count_active_source_members(
                    session,
                    source.id,
                )
            )

            reached = False
            limit_text = ""

            if (
                source.join_limit is not None
                and source.joined_count
                >= source.join_limit
            ):
                reached = True
                limit_text = (
                    f"{source.joined_count}/"
                    f"{source.join_limit} присоединений"
                )

            elif (
                source.active_limit is not None
                and active_count
                >= source.active_limit
            ):
                reached = True
                limit_text = (
                    f"{active_count}/"
                    f"{source.active_limit} "
                    f"активных подписчиков"
                )

            if reached:
                source.active = False

                group = await session.scalar(
                    select(OPGroup).where(
                        OPGroup.id
                        == source.group_id
                    )
                )

                notifications.append(
                    (
                        source,
                        group,
                        limit_text,
                    )
                )

        await session.commit()

    for source, group, limit_text in notifications:
        await notify_source_limit_reached(
            bot=bot,
            source=source,
            group=group,
            limit_text=limit_text,
        )


def status_keyboard(
    sources: list[OPSource],
    group_id: int,
):
    buttons = []

    for source in sources:
        buttons.append(
            InlineKeyboardButton(
                text=source.title[:24],
                callback_data=(
                    f"op:disable_ask:"
                    f"{group_id}:{source.id}"
                ),
            )
        )

    keyboard = []

    for index in range(
        0,
        len(buttons),
        2,
    ):
        keyboard.append(
            buttons[index:index + 2]
        )

    if sources:
        keyboard.append([
            InlineKeyboardButton(
                text="Отключить все ОП",
                icon_custom_emoji_id="5368454557288391017",
                callback_data=(
                    f"op:disable_all_ask:"
                    f"{group_id}"
                ),
            )
        ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard
    )


async def build_status_text(
    sources: list[OPSource],
) -> str:
    lines = [
        f"<b>Ваши активные ОП: "
        f"{len(sources)}</b>",
        "",
    ]

    async with async_session() as session:
        for source in sources:
            if source.source_type == SOURCE_BOT:
                icon = "🤖"
                identifier = (
                    source.connected_bot_id
                    or source.source_key
                )
            else:
                icon = "💬"
                identifier = (
                    source.source_chat_id
                    or source.source_key
                )

            link = source.invite_link

            if (
                not link
                and source.username
            ):
                link = (
                    f"https://t.me/"
                    f"{source.username.lstrip('@')}"
                )

            active_count = (
                await count_active_source_members(
                    session,
                    source.id,
                )
            )

            if source.active_limit is not None:
                counter_label = (
                    "Активные подписчики"
                )

                counter_text = (
                    f"{active_count}/"
                    f"{source.active_limit}"
                )

            elif source.join_limit is not None:
                counter_label = (
                    "Присоединения"
                )

                counter_text = (
                    f"{source.joined_count}/"
                    f"{source.join_limit}"
                )

            else:
                counter_label = (
                    "Присоединения"
                )

                counter_text = str(
                    source.joined_count
                )

            lines.extend([
                f"{escape(link or source.source_key)}",
                f"┣ {emoji.s34} <code>{identifier}</code>",
                f"┣ {icon} <b>{escape(source.title)}</b>",
                f"┣ {emoji.s35} {counter_label}: "
                f"<b>{counter_text}</b>",
                f"┗ {emoji.s36} Активна до: "
                f"<b>{format_expiration(source)}</b>",
                "",
            ])

    return "\n".join(lines)


@router.message(
    Command("status")
)
async def status_command(
    message: Message,
    bot: Bot,
):
    if message.chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return

    if not await user_can_manage_op(
        bot,
        message.chat.id,
        message.from_user.id,
    ):
        return await message.reply(
            f"{emoji.s34}Недостаточно прав."
        )

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == message.chat.id
            )
        )

        if group is None:
            return await message.reply(
                f"{emoji.s34}Группа не подключена."
            )

        sources = (
            await session.execute(
                select(OPSource)
                .where(
                    OPSource.group_id == group.id,
                    OPSource.active.is_(True),
                )
                .order_by(OPSource.id.asc())
            )
        ).scalars().all()

    await message.reply(
        await build_status_text(sources),
        parse_mode="HTML",
        reply_markup=status_keyboard(
            sources,
            group.id,
        ),
        disable_web_page_preview=True,
    )


@router.callback_query(
    F.data.startswith("op:disable_ask:")
)
async def disable_source_ask(
    callback: CallbackQuery,
    bot: Bot,
):
    _, _, group_id_raw, source_id_raw = (
        callback.data.split(":")
    )

    group_id = int(group_id_raw)
    source_id = int(source_id_raw)

    if not await callback_user_can_manage_group(
        callback,
        group_id,
        bot,
    ):
        return

    async with async_session() as session:
        source = await session.scalar(
            select(OPSource).where(
                OPSource.id == source_id,
                OPSource.group_id == group_id,
                OPSource.active.is_(True),
            )
        )

    if source is None:
        return await callback.answer(
            f"{emoji.s34}ОП уже отключена.",
            show_alert=True,
        )

    await safe_edit(
        callback,
        f"{emoji.s34}Вы уверены, что хотите отключить ОП для:\n\n"

        f"<b>{escape(source.title)}</b>?",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Да, отключить",
                        style="danger",
                        icon_custom_emoji_id="5319260826513742496",
                        callback_data=(
                            f"op:disable_confirm:"
                            f"{group_id}:{source_id}"
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Назад",
                        style="primary",
                        icon_custom_emoji_id="5141271519137105905",
                        callback_data=(
                            f"op:status_callback:"
                            f"{group_id}"
                        ),
                    )
                ],
            ]
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:disable_confirm:")
)
async def disable_source_confirm(
    callback: CallbackQuery,
    bot: Bot,
):
    _, _, group_id_raw, source_id_raw = (
        callback.data.split(":")
    )

    group_id = int(group_id_raw)
    source_id = int(source_id_raw)

    if not await callback_user_can_manage_group(
        callback,
        group_id,
        bot,
    ):
        return

    async with async_session() as session:
        source = await session.scalar(
            select(OPSource)
            .where(
                OPSource.id == source_id,
                OPSource.group_id == group_id,
            )
            .with_for_update()
        )

        if source is not None:
            source.active = False

        await session.commit()

    await render_status_callback(
        callback,
        group_id,
        bot,
    )


async def render_status_callback(
    callback: CallbackQuery,
    group_id: int,
    bot: Bot,
):
    if not await callback_user_can_manage_group(
        callback,
        group_id,
        bot,
    ):
        return

    async with async_session() as session:
        sources = (
            await session.execute(
                select(OPSource)
                .where(
                    OPSource.group_id == group_id,
                    OPSource.active.is_(True),
                )
                .order_by(OPSource.id.asc())
            )
        ).scalars().all()

    await safe_edit(
        callback,
        await build_status_text(sources),
        status_keyboard(
            sources,
            group_id,
        ),
    )

    await callback.answer()


@router.callback_query(
    F.data.startswith("op:status_callback:")
)
async def status_callback(
    callback: CallbackQuery,
    bot: Bot,
):
    group_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    await render_status_callback(
        callback,
        group_id,
        bot,
    )


@router.message(
    Command("unsetup")
)
async def unsetup_command(
    message: Message,
    command: CommandObject,
    bot: Bot,
):
    if message.chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return

    if not await user_can_manage_op(
        bot,
        message.chat.id,
        message.from_user.id,
    ):
        return await message.reply(
            f"{emoji.s34}Недостаточно прав."
        )

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == message.chat.id
            )
        )

        if group is None:
            return await message.reply(
                f"{emoji.s34}Группа не подключена."
            )

        target = (
            command.args or ""
        ).strip()

        if target:
            if target.startswith("@"):
                source_key = (
                    normalize_username(target)
                    .lower()
                )
            else:
                source_key = target

            source = await session.scalar(
                select(OPSource).where(
                    OPSource.group_id == group.id,
                    OPSource.source_key == source_key,
                    OPSource.active.is_(True),
                )
            )

            if source is None:
                return await message.reply(
                    f"{emoji.s34}Активная ОП не найдена."
                )

            await message.reply(
                f"{emoji.s34}Отключить ОП для "
                f"<b>{escape(source.title)}</b>?",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="Да, отключить",
                                callback_data=(
                                    f"op:disable_confirm:"
                                    f"{group.id}:{source.id}"
                                ),
                            )
                        ]
                    ]
                ),
            )

            return

    await message.reply(
        f"{emoji.s34}Вы уверены, что хотите отключить "
        "<b>все обязательные подписки</b>?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Да, отключить все",
                        style="danger",
                        icon_custom_emoji_id="5319260826513742496",
                        callback_data=(
                            f"op:disable_all_confirm:"
                            f"{group.id}"
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Отмена",
                        style="primary",
                        icon_custom_emoji_id="5141271519137105905",
                        callback_data=(
                            f"op:status_callback:"
                            f"{group.id}"
                        ),
                    )
                ],
            ]
        ),
    )


@router.callback_query(
    F.data.startswith("op:disable_all_confirm:")
)
async def disable_all_confirm(
    callback: CallbackQuery,
    bot: Bot,
):
    group_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    if not await callback_user_can_manage_group(
        callback,
        group_id,
        bot,
    ):
        return

    async with async_session() as session:
        sources = (
            await session.execute(
                select(OPSource).where(
                    OPSource.group_id == group_id,
                    OPSource.active.is_(True),
                )
            )
        ).scalars().all()

        for source in sources:
            source.active = False

        await session.commit()

    await render_status_callback(
        callback,
        group_id,
        bot,
    )


@router.callback_query(
    F.data.startswith("op:disable_all_ask:")
)
async def disable_all_ask(
    callback: CallbackQuery,
    bot: Bot,
):
    group_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    if not await callback_user_can_manage_group(
        callback,
        group_id,
        bot,
    ):
        return

    await safe_edit(
        callback,
        "Вы уверены, что хотите отключить "
        "<b>все ОП</b> в этой группе?",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Да, отключить все",
                        style="danger",
                        icon_custom_emoji_id="5319260826513742496",
                        callback_data=(
                            f"op:disable_all_confirm:"
                            f"{group_id}"
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Назад",
                        style="primary",
                        icon_custom_emoji_id="5141271519137105905",
                        callback_data=(
                            f"op:status_callback:"
                            f"{group_id}"
                        ),
                    )
                ],
            ]
        ),
    )

    await callback.answer()


@router.message(
    F.chat.type.in_({
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    })
)
async def enforce_subscription(
    message: Message,
    bot: Bot,
):
    user = message.from_user

    if user is None or user.is_bot:
        return

    if (
        message.text
        and message.text.startswith("/")
    ):
        return

    async with async_session() as session:
        group = await session.scalar(
            select(OPGroup).where(
                OPGroup.chat_id == message.chat.id
            )
        )

        if group is None:
            return

        if await user_is_whitelisted(
            group.id,
            user.id,
        ):
            return

        if await user_is_any_admin(
            bot,
            group.chat_id,
            user.id,
        ):
            return

        if (
            group.delayed_check_after_messages
            > 0
        ):
            counter = await session.scalar(
                select(OPUserCounter)
                .where(
                    OPUserCounter.group_id
                    == group.id,

                    OPUserCounter.user_id
                    == user.id,
                )
                .with_for_update()
            )

            if counter is None:
                counter = OPUserCounter(
                    group_id=group.id,
                    user_id=user.id,
                    messages_count=1,
                )

                session.add(counter)

                current_count = 1

            else:
                counter.messages_count += 1

                current_count = (
                    counter.messages_count
                )

            await session.commit()

            if (
                current_count
                <= group.delayed_check_after_messages
            ):
                return

    missing_sources = await get_missing_sources(
        bot,
        group,
        user.id,
    )

    if not missing_sources:
        if group.auto_restrict:
            await unmute_user(
                bot,
                group.chat_id,
                user.id,
            )

        return

    try:
        await message.delete()
    except Exception:
        pass

    if group.auto_restrict:
        await mute_user(
            bot,
            group.chat_id,
            user.id,
        )

    bot_info = await bot.get_me()

    keyboard = missing_sources_keyboard(
        missing_sources,
        bot_info.username,
    )

    user_link = (
        f'<a href="tg://user?id={user.id}">'
        f'{escape(user.full_name)}'
        f'</a>'
    )

    text = (
        f"{emoji.s34}{user_link}, чтобы писать в чат, "
        "необходимо быть подписаным на канал:"
    )

    if any(
        source.source_type == SOURCE_BOT
        for source in missing_sources
    ):
        text += (
            ""
        )

    if not group.hide_links:
        names = []

        for source in missing_sources:
            names.append(
                source.username
                or source.title
            )

        if names:
            text += (
                "\n\n"
                + " ".join(
                    escape(name)
                    for name in names
                )
            )

    sent = await bot.send_message(
        chat_id=group.chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )

    if group.delete_delay_seconds > 0:
        asyncio.create_task(
            delete_message_later(
                bot,
                group.chat_id,
                sent.message_id,
                group.delete_delay_seconds,
            )
        )


async def op_expiration_checker(
    bot: Bot,
):
    while True:
        try:
            async with async_session() as session:
                sources = (
                    await session.execute(
                        select(OPSource).where(
                            OPSource.active.is_(True),
                            OPSource.expires_at.is_not(None),
                            OPSource.expires_at <= utcnow(),
                        )
                    )
                ).scalars().all()

                for source in sources:
                    source.active = False

                    already_notified = await session.scalar(
                        select(
                            OPExpirationNotification.id
                        ).where(
                            OPExpirationNotification.source_id
                            == source.id
                        )
                    )

                    if already_notified is not None:
                        continue

                    group = await session.scalar(
                        select(OPGroup).where(
                            OPGroup.id == source.group_id
                        )
                    )

                    session.add(
                        OPExpirationNotification(
                            source_id=source.id
                        )
                    )

                    if group is not None:
                        try:
                            await bot.send_message(
                                chat_id=group.owner_id,
                                text=(
                                    f"<b>{emoji.s34} Срок ОП завершён</b>\n\n"

                                    f"Группа: "
                                    f"<b>{escape(group.title)}</b>\n"

                                    f"Ресурс: "
                                    f"<b>{escape(source.title)}</b>\n\n"

                                    "Обязательная подписка "
                                    "автоматически отключена."
                                ),
                                parse_mode="HTML",
                            )
                        except Exception:
                            pass


                count_limited_sources = (
                    await session.execute(
                        select(OPSource).where(
                            OPSource.active.is_(True),
                            (
                                OPSource.active_limit.is_not(None)
                                | OPSource.join_limit.is_not(None)
                            ),
                        )
                    )
                ).scalars().all()

                for limited_source in count_limited_sources:
                    active_count = (
                        await count_active_source_members(
                            session,
                            limited_source.id,
                        )
                    )

                    reached = False

                    if (
                        limited_source.join_limit is not None
                        and limited_source.joined_count
                        >= limited_source.join_limit
                    ):
                        reached = True

                    elif (
                        limited_source.active_limit is not None
                        and active_count
                        >= limited_source.active_limit
                    ):
                        reached = True

                    if reached:
                        limited_source.active = False

                await session.commit()

        except Exception as error:
            print(
                f"{emoji.s34}OP expiration checker error:",
                error,
            )

        await asyncio.sleep(30)


@router.callback_query(
    F.data == "op:none"
)
async def none_callback(
    callback: CallbackQuery,
):
    await callback.answer()