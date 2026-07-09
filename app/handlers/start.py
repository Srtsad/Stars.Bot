from aiogram import Router, F, Bot
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
    ChatJoinRequest
)
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import Subscription, BotLink, User
from app.database.requests import add_user
from app.utils import emoji
from app.keyboards.main_menu import get_main_menu
from aiogram.enums import ParseMode
from aiogram.types import ReplyKeyboardRemove
router = Router()

# =========================
# CONFIG
# =========================
MANDATORY_CHAT_ID = -1003753861344
MANDATORY_CHAT_LINK = "https://t.me/+1vdGkLfJs3c4Njgy"


# =========================
# /START
# =========================
@router.message(F.text.startswith("/start"))
async def start_handler(message: Message):
    async with async_session() as session:

        # Ищем пользователя
        user = await session.scalar(
            select(User).where(
                User.telegram_id == message.from_user.id
            )
        )

        # Получаем реферала из ссылки
        referrer_id = None
        parts = (message.text or "").split(maxsplit=1)

        if len(parts) > 1 and parts[1].startswith("ref_"):
            try:
                referrer_id = int(parts[1][4:])
            except Exception:
                referrer_id = None

        # Новый пользователь
        if user is None:

            user = User(
                telegram_id=message.from_user.id,
                username=message.from_user.username,
                full_name=message.from_user.full_name,
                referrer_id=None
            )

            if (
                referrer_id
                and referrer_id != message.from_user.id
            ):
                referrer = await session.scalar(
                    select(User).where(
                        User.telegram_id == referrer_id
                    )
                )

                if referrer:
                    user.referrer_id = referrer_id

            session.add(user)

        # Уже существующий пользователь
        else:
            user.username = message.from_user.username
            user.full_name = message.from_user.full_name

        await session.commit()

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
        subs = (await session.execute(select(Subscription))).scalars().all()
        bots = (await session.execute(select(BotLink))).scalars().all()
    kb = [
        [
            InlineKeyboardButton(
                text="Подписаться",
                url=MANDATORY_CHAT_LINK,
                icon_custom_emoji_id="4990325649433429541",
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
                url=sub.invite_link or "https://t.me/",
                icon_custom_emoji_id="4990325649433429541",
                style="success",
            )
        ])
    for bot_link in bots:
        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                icon_custom_emoji_id="4990325649433429541",
                style="success",
                url=bot_link.link
            )
        ])
    kb.append([
        InlineKeyboardButton(
            text="Проверить подписку!",
            callback_data="check_subs",
            icon_custom_emoji_id="5951762148886582569",
            style="primary",
        )
    ])


    await message.answer(
        f"{emoji.s2} <b>Доступ к боту</b>\n\n"
        f"<blockquote>"
        f"{emoji.s1} Подпишись на все каналы ниже.\n\n"
        f"{emoji.s3} После подписки нажми кнопку <b>«Проверить подписку»</b>."
        f"</blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb)
    )

# =========================
# JOIN REQUEST (ТОЛЬКО ОБЯЗАТЕЛЬНЫЙ)
# =========================
@router.chat_join_request()
async def approve_request(request: ChatJoinRequest):

    if request.chat.id != MANDATORY_CHAT_ID:
        return

    try:
        await request.approve()
    except Exception:
        pass


# =========================
# CHECK SUBSCRIPTIONS
# =========================
@router.callback_query(F.data == "check_subs")
async def check_subs(call: CallbackQuery, bot: Bot):

    await call.answer()

    # =========================
    # 1. ОБЯЗАТЕЛЬНЫЙ КАНАЛ (100% Telegram API)
    # =========================
    try:
        member = await bot.get_chat_member(
            chat_id=MANDATORY_CHAT_ID,
            user_id=call.from_user.id
        )

        if member.status in ("left", "kicked"):
            raise Exception()

    except Exception:
        try:
            await call.message.delete()
        except TelegramBadRequest:
            pass

        await call.message.answer(
            f"<b>{emoji.s4} Ты не подписан на обязательный канал.</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Подписаться",
                            url=MANDATORY_CHAT_LINK,
                            icon_custom_emoji_id="4990325649433429541",
                            style="success",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="Проверить снова!",
                            callback_data="check_subs",
                            icon_custom_emoji_id="5951762148886582569",
                            style="primary",
                        )
                    ]
                ]
            )
        )
        return

    # =========================
    # 2. ДОП КАНАЛЫ (ВСЕ ИЗ БД)
    # =========================
    async with async_session() as session:
        subs = (await session.execute(select(Subscription))).scalars().all()
        bots = (await session.execute(select(BotLink))).scalars().all()
    not_subscribed = []

    for sub in subs:

        # ❌ ИСКЛЮЧАЕМ JOIN REQUEST КАНАЛЫ
        # (те где ссылка типа t.me/+xxxx)
        if sub.invite_link and "+" in sub.invite_link:
            continue

        # ❌ если нет chat_id — тоже пропускаем
        if not sub.chat_id:
            continue

        try:
            member = await bot.get_chat_member(
                chat_id=sub.chat_id,
                user_id=call.from_user.id
            )

            if member.status in ("left", "kicked"):
                not_subscribed.append(sub)

        except Exception:
            not_subscribed.append(sub)

    # =========================
    # 3. ВСЁ ОК
    # =========================
    if not not_subscribed:
        await call.message.delete()

        await call.message.answer(
            f"<b>{emoji.s4} Добро пожаловать!</b>\n\n"
            "<blockquote>"
            f"{emoji.s5} Не забывай забирать ежедневный бонус!\n\n"
            f"{emoji.s6} Получай звёзды за простые задания.\n"
            f"{emoji.s7} Или выставляй свои задания и зарабатывай ещё больше."
            "</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=get_main_menu()
        )
        return

    # =========================
    # 4. НЕ ПОДПИСАН
    # =========================
    kb = []

    # Обязательный канал
    kb.append([
        InlineKeyboardButton(
            text="Подписаться",
            url=MANDATORY_CHAT_LINK,
            icon_custom_emoji_id="4990325649433429541",
            style="success",
        )
    ])

    # Все каналы из БД
    for sub in subs:
        if sub.chat_id == MANDATORY_CHAT_ID:
            continue

        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                url=sub.invite_link or "https://t.me/",
                icon_custom_emoji_id="4990325649433429541",
                style="success",
            )
        ])

    # Все боты (если выводишь их)
    async with async_session() as session:
        bots = (await session.execute(select(BotLink))).scalars().all()

    for bot in bots:
        kb.append([
            InlineKeyboardButton(
                text="Подписаться",
                icon_custom_emoji_id="4990325649433429541",
                style="success",
                url=bot.link
            )
        ])

    kb.append([
        InlineKeyboardButton(
            text="Проверить снова!",
            callback_data="check_subs",
            icon_custom_emoji_id="5951762148886582569",
            style="primary",
        )
    ])
    try:
        await call.message.delete()
    except TelegramBadRequest:
        pass

    await call.message.answer(
        f"{emoji.s4} <b>Ты не подписан на все каналы!</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb)
    )
