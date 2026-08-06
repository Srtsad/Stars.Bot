from aiogram import Router, F, Bot
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
    ChatJoinRequest,
)
from aiogram.exceptions import TelegramBadRequest
from aiogram.enums import ParseMode

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.db import async_session
from app.database.models import Subscription, BotLink, User
from app.database.op_models import (
    OPBotVerification,
    OPGroup,
    OPSource,
)
from app.utils import emoji
from app.keyboards.main_menu import get_main_menu


router = Router()


# =========================
# CONFIG
# =========================

MANDATORY_CHAT_ID = -1003753861344
MANDATORY_CHAT_LINK = "https://t.me/+1vdGkLfJs3c4Njgy"


# =========================
# HELPERS
# =========================

def get_start_payload(
    message: Message,
) -> str | None:
    parts = (
        message.text or ""
    ).split(
        maxsplit=1
    )

    if len(parts) < 2:
        return None

    return parts[1].strip()


async def get_or_create_user(
    message: Message,
    referrer_id: int | None = None,
) -> User:
    async with async_session() as session:
        user = await session.scalar(
            select(User).where(
                User.telegram_id
                == message.from_user.id
            )
        )

        if user is None:
            user = User(
                telegram_id=message.from_user.id,
                username=message.from_user.username,
                full_name=message.from_user.full_name,
                referrer_id=None,
            )

            if (
                referrer_id
                and referrer_id
                != message.from_user.id
            ):
                referrer = await session.scalar(
                    select(User).where(
                        User.telegram_id
                        == referrer_id
                    )
                )

                if referrer is not None:
                    user.referrer_id = (
                        referrer_id
                    )

            session.add(user)

        else:
            user.username = (
                message.from_user.username
            )

            user.full_name = (
                message.from_user.full_name
            )

        await session.commit()

        return user


async def process_op_transition(
    message: Message,
    source_id: int,
) -> bool:
    source = None
    target_link = None
    bot_title = None
    limit_reached = False
    limit_text = None
    owner_id = None
    group_title = None

    async with async_session() as session:
        source = await session.scalar(
            select(OPSource)
            .where(
                OPSource.id == source_id,
                OPSource.source_type == "bot",
                OPSource.active.is_(True),
            )
            .with_for_update()
        )

        if source is None:
            await message.answer(
                "❌ Этот переходник больше не активен."
            )
            return True

        verification = await session.scalar(
            select(OPBotVerification).where(
                OPBotVerification.source_id
                == source.id,

                OPBotVerification.user_id
                == message.from_user.id,
            )
        )

        is_first_transition = (
            verification is None
        )

        if is_first_transition:
            session.add(
                OPBotVerification(
                    source_id=source.id,
                    user_id=message.from_user.id,
                )
            )

            source.joined_count = (
                int(source.joined_count or 0)
                + 1
            )

            if (
                source.join_limit is not None
                and source.joined_count
                >= source.join_limit
            ):
                source.active = False
                limit_reached = True
                limit_text = (
                    f"{source.joined_count}/"
                    f"{source.join_limit}"
                )

                group = await session.scalar(
                    select(OPGroup).where(
                        OPGroup.id == source.group_id
                    )
                )

                if group is not None:
                    owner_id = group.owner_id
                    group_title = group.title

        target_link = (
            source.invite_link
            or (
                f"https://t.me/"
                f"{source.username.lstrip('@')}"
                if source.username
                else None
            )
        )

        bot_title = (
            f"@{source.username.lstrip('@')}"
            if source.username
            else source.title
        )

        try:
            await session.commit()

        except IntegrityError:
            await session.rollback()

    if not target_link:
        await message.answer(
            "❌ У переходника отсутствует ссылка на бота."
        )
        return True

    await message.answer(
        "<b>✅ Переход подтверждён</b>\n\n"

        f"Теперь откройте бота "
        f"<b>{bot_title}</b> и нажмите "
        f"<b>Start</b>.\n\n"

        "После этого можете вернуться в чат.",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Перейти в бота",
                        url=target_link,
                    )
                ]
            ]
        ),
    )

    if (
        limit_reached
        and owner_id is not None
    ):
        try:
            await message.bot.send_message(
                chat_id=owner_id,
                text=(
                    "<b>✅ Лимит ОП достигнут</b>\n\n"
                    f"Группа: <b>{group_title}</b>\n"
                    f"Бот: <b>{bot_title}</b>\n"
                    f"Переходы: <b>{limit_text}</b>\n\n"
                    "Обязательная подписка автоматически отключена."
                ),
                parse_mode=ParseMode.HTML,
            )

        except Exception:
            pass

    return True


# =========================
# /START
# =========================

@router.message(
    F.text.startswith("/start")
)
async def start_handler(
    message: Message,
):
    payload = get_start_payload(
        message
    )

    referrer_id = None

    if (
        payload
        and payload.startswith("ref_")
    ):
        try:
            referrer_id = int(
                payload[4:]
            )

        except ValueError:
            referrer_id = None

    await get_or_create_user(
        message=message,
        referrer_id=referrer_id,
    )

    if (
        payload
        and payload.startswith(
            "op_verify_"
        )
    ):
        try:
            source_id = int(
                payload.removeprefix(
                    "op_verify_"
                )
            )

        except ValueError:
            await message.answer(
                "❌ Неверная ссылка переходника."
            )

            return

        await process_op_transition(
            message=message,
            source_id=source_id,
        )

        return

    async with async_session() as session:
        subs = (
            await session.execute(
                select(Subscription)
            )
        ).scalars().all()

        bots = (
            await session.execute(
                select(BotLink)
            )
        ).scalars().all()

    kb = [
        [
            InlineKeyboardButton(
                text="Подписаться",
                url=MANDATORY_CHAT_LINK,
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
            )
        ]
    ]

    for sub in subs:
        if sub.chat_id == MANDATORY_CHAT_ID:
            continue

        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                url=(
                    sub.invite_link
                    or "https://t.me/"
                ),
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
            )
        ])

    for bot_link in bots:
        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
                url=bot_link.link,
            )
        ])

    kb.append([
        InlineKeyboardButton(
            text="Проверить подписку!",
            callback_data="check_subs",
            icon_custom_emoji_id=(
                "5951762148886582569"
            ),
            style="primary",
        )
    ])

    await message.answer(
        f"{emoji.s2} <b>Доступ к боту</b>\n\n"

        f"<blockquote>"
        f"{emoji.s1} Подпишись на все каналы ниже.\n\n"
        f"{emoji.s3} После подписки нажми кнопку "
        f"<b>«Проверить подписку»</b>."
        f"</blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=kb
        ),
    )


# =========================
# JOIN REQUEST
# =========================

@router.chat_join_request()
async def approve_request(
    request: ChatJoinRequest,
):
    if request.chat.id != MANDATORY_CHAT_ID:
        return

    try:
        await request.approve()

    except Exception:
        pass


# =========================
# CHECK SUBSCRIPTIONS
# =========================

@router.callback_query(
    F.data == "check_subs"
)
async def check_subs(
    call: CallbackQuery,
    bot: Bot,
):
    await call.answer()

    try:
        member = await bot.get_chat_member(
            chat_id=MANDATORY_CHAT_ID,
            user_id=call.from_user.id,
        )

        if member.status in (
            "left",
            "kicked",
        ):
            raise RuntimeError

    except Exception:
        try:
            await call.message.delete()

        except TelegramBadRequest:
            pass

        await call.message.answer(
            f"<b>{emoji.s4} Ты не подписан "
            f"на обязательный канал.</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Подписаться",
                            url=MANDATORY_CHAT_LINK,
                            icon_custom_emoji_id=(
                                "4990325649433429541"
                            ),
                            style="success",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="Проверить снова!",
                            callback_data="check_subs",
                            icon_custom_emoji_id=(
                                "5951762148886582569"
                            ),
                            style="primary",
                        )
                    ],
                ]
            ),
        )

        return

    async with async_session() as session:
        subs = (
            await session.execute(
                select(Subscription)
            )
        ).scalars().all()

        bots = (
            await session.execute(
                select(BotLink)
            )
        ).scalars().all()

    not_subscribed = []

    for sub in subs:
        if (
            sub.invite_link
            and "+"
            in sub.invite_link
        ):
            continue

        if not sub.chat_id:
            continue

        try:
            member = await bot.get_chat_member(
                chat_id=sub.chat_id,
                user_id=call.from_user.id,
            )

            if member.status in (
                "left",
                "kicked",
            ):
                not_subscribed.append(
                    sub
                )

        except Exception:
            not_subscribed.append(
                sub
            )

    if not not_subscribed:
        try:
            await call.message.delete()

        except TelegramBadRequest:
            pass

        await call.message.answer(
            f"<b>{emoji.s4} Добро пожаловать!</b>\n\n"

            "<blockquote>"
            f"{emoji.s5} Не забывай забирать "
            f"ежедневный бонус!\n\n"
            f"{emoji.s6} Получай звёзды "
            f"за простые задания.\n"
            f"{emoji.s7} Или выставляй свои задания "
            f"и зарабатывай ещё больше."
            "</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=get_main_menu(),
        )

        return

    kb = [
        [
            InlineKeyboardButton(
                text="Подписаться",
                url=MANDATORY_CHAT_LINK,
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
            )
        ]
    ]

    for sub in subs:
        if sub.chat_id == MANDATORY_CHAT_ID:
            continue

        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                url=(
                    sub.invite_link
                    or "https://t.me/"
                ),
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
            )
        ])

    for bot_link in bots:
        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                icon_custom_emoji_id=(
                    "4990325649433429541"
                ),
                style="success",
                url=bot_link.link,
            )
        ])

    kb.append([
        InlineKeyboardButton(
            text="Проверить снова!",
            callback_data="check_subs",
            icon_custom_emoji_id=(
                "5951762148886582569"
            ),
            style="primary",
        )
    ])

    try:
        await call.message.delete()

    except TelegramBadRequest:
        pass

    await call.message.answer(
        f"{emoji.s4} "
        f"<b>Ты не подписан на все каналы!</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=kb
        ),
    )