from __future__ import annotations

import os

from datetime import datetime, timezone
from decimal import Decimal
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from sqlalchemy import func, select

from app.database.db import async_session
from app.database.models import User
from app.database.referral_models import (
    PartnerApplication,
    ReferralProfile,
)
from app.services.referral_service import (
    LEVELS,
    PARTNER_LEVEL,
    PARTNER_PERCENT,
    PARTNER_REFERRAL_COINS,
    PARTNER_REFERRAL_STARS,
    calculate_level,
    ensure_profile,
)


router = Router(
    name="referral_partnership"
)


OWNER_ID = int(
    os.getenv(
        "PARTNERSHIP_OWNER_ID",
        os.getenv(
            "PROMO_OWNER_ID",
            "0",
        ),
    )
)

MIN_PARTNER_SUBSCRIBERS = 1000


class PartnerState(StatesGroup):
    waiting_channel = State()


def utcnow() -> datetime:
    return datetime.now(
        timezone.utc
    )


def is_owner(
    user_id: int,
) -> bool:
    return (
        OWNER_ID > 0
        and user_id == OWNER_ID
    )


def format_number(
    value,
) -> str:
    value = Decimal(
        str(value or 0)
    )

    if value == value.to_integral():
        return str(
            int(value)
        )

    return (
        format(value, "f")
        .rstrip("0")
        .rstrip(".")
    )


def main_keyboard(
    referral_link: str,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏆 Система уровней",
                    callback_data="partner:levels",
                ),
                InlineKeyboardButton(
                    text="🤝 Партнёрство",
                    callback_data="partner:info",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔗 Скопировать рефку",
                    copy_text=CopyTextButton(
                        text=referral_link,
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Обновить",
                    callback_data="partner:refresh",
                )
            ],
        ]
    )


def back_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="partner:refresh",
                )
            ]
        ]
    )


def apply_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📨 Подать заявку",
                    callback_data="partner:apply",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="partner:refresh",
                )
            ],
        ]
    )


def review_keyboard(
    application_id: int,
):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Одобрить",
                    callback_data=(
                        f"partner:approve:"
                        f"{application_id}"
                    ),
                ),
                InlineKeyboardButton(
                    text="❌ Отказать",
                    callback_data=(
                        f"partner:reject:"
                        f"{application_id}"
                    ),
                ),
            ]
        ]
    )


async def build_referral_link(
    bot: Bot,
    user_id: int,
) -> str:
    info = await bot.get_me()

    return (
        f"https://t.me/{info.username}"
        f"?start=ref_{user_id}"
    )


async def render_menu(
    event: Message | CallbackQuery,
    bot: Bot,
):
    user_id = event.from_user.id

    async with async_session() as session:
        profile = await ensure_profile(
            session,
            user_id,
        )

        total_referrals = await session.scalar(
            select(
                func.count(
                    User.telegram_id
                )
            ).where(
                User.referrer_id == user_id
            )
        )

        profile.total_referrals = int(
            total_referrals or 0
        )

        if (
            profile.partner_status
            == "approved"
        ):
            level = PARTNER_LEVEL
            percent = PARTNER_PERCENT
            status = "🤝 Партнёр"
        else:
            level = calculate_level(
                profile.active_referrals
            )

            profile.level = level
            percent = LEVELS[level][1]

            if (
                profile.partner_status
                == "pending"
            ):
                status = (
                    "⏳ Заявка рассматривается"
                )
            else:
                status = (
                    "👤 Обычный пользователь"
                )

        active_referrals = (
            profile.active_referrals
        )
        earned_coins = (
            profile.earned_coins
        )
        earned_stars = (
            profile.earned_stars
        )

        await session.commit()

    referral_link = await build_referral_link(
        bot,
        user_id,
    )

    text = (
        "<b>🤝 Партнёрство и рефералы</b>\n\n"

        f"Статус: <b>{status}</b>\n"
        f"Уровень: <b>{level}</b>\n"
        f"Доход от трат: "
        f"<b>{format_number(percent)}%</b>\n\n"

        f"Всего приглашено: "
        f"<b>{int(total_referrals or 0)}</b>\n"

        f"Активных рефералов: "
        f"<b>{active_referrals}</b>\n\n"

        f"Заработано Coins: "
        f"<b>{format_number(earned_coins)}</b>\n"

        f"Заработано Stars: "
        f"<b>{format_number(earned_stars)}⭐</b>\n\n"

        "<b>Ваша реферальная ссылка:</b>\n"
        f"<code>{escape(referral_link)}</code>"
    )

    markup = main_keyboard(
        referral_link
    )

    if isinstance(
        event,
        CallbackQuery,
    ):
        try:
            await event.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=markup,
                disable_web_page_preview=True,
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in str(error).lower():
                raise
    else:
        await event.answer(
            text,
            parse_mode="HTML",
            reply_markup=markup,
            disable_web_page_preview=True,
        )


@router.message(
    F.text == "Партнёрство"
)
async def partnership_entry(
    message: Message,
    bot: Bot,
    state: FSMContext,
):
    await state.clear()

    await render_menu(
        message,
        bot,
    )


@router.message(
    Command("partner")
)
async def partnership_command(
    message: Message,
    bot: Bot,
    state: FSMContext,
):
    await state.clear()

    await render_menu(
        message,
        bot,
    )


@router.callback_query(
    F.data == "partner:refresh"
)
async def refresh_menu(
    callback: CallbackQuery,
    bot: Bot,
):
    await callback.answer(
        "Статистика обновлена."
    )

    await render_menu(
        callback,
        bot,
    )


@router.callback_query(
    F.data == "partner:levels"
)
async def show_levels(
    callback: CallbackQuery,
):
    lines = [
        "<b>🏆 Система уровней</b>",
        "",
        "Обычные уровни получают только Coins.",
        "Процент начисляется с реальных трат рефералов.",
        "",
    ]

    for level in range(1, 11):
        required, percent, bonus = (
            LEVELS[level]
        )

        lines.extend([
            f"<b>{level} уровень</b>",
            f"┣ Активных рефералов: "
            f"<b>{required}</b>",
            f"┣ Доход от трат: "
            f"<b>{format_number(percent)}%</b>",
            f"┗ За нового активного: "
            f"<b>{format_number(bonus)} Coins</b>",
            "",
        ])

    lines.extend([
        f"<b>{PARTNER_LEVEL} уровень — Партнёр</b>",
        f"┣ Доход от трат: "
        f"<b>{format_number(PARTNER_PERCENT)}%</b>",
        f"┣ За активного: "
        f"<b>{format_number(PARTNER_REFERRAL_COINS)} Coins</b>",
        f"┗ Дополнительно: "
        f"<b>{format_number(PARTNER_REFERRAL_STARS)}⭐</b>",
    ])

    await callback.message.edit_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=back_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data == "partner:info"
)
async def partner_info(
    callback: CallbackQuery,
):
    await callback.message.edit_text(
        "<b>🤝 Партнёрская программа</b>\n\n"

        f"Критерий: минимум "
        f"<b>{MIN_PARTNER_SUBSCRIBERS} подписчиков</b> "
        "в канале или группе.\n\n"

        f"После одобрения:\n"
        f"• уровень <b>{PARTNER_LEVEL}</b>;\n"
        f"• <b>{format_number(PARTNER_PERCENT)}%</b> "
        "от трат рефералов;\n"
        f"• <b>{format_number(PARTNER_REFERRAL_COINS)} Coins</b> "
        "за каждого активного реферала;\n"
        f"• <b>{format_number(PARTNER_REFERRAL_STARS)}⭐</b> "
        "за каждого активного реферала.",
        parse_mode="HTML",
        reply_markup=apply_keyboard(),
    )

    await callback.answer()


@router.callback_query(
    F.data == "partner:apply"
)
async def start_application(
    callback: CallbackQuery,
    state: FSMContext,
):
    async with async_session() as session:
        pending = await session.scalar(
            select(PartnerApplication).where(
                PartnerApplication.user_id
                == callback.from_user.id,

                PartnerApplication.status
                == "pending",
            )
        )

        profile = await ensure_profile(
            session,
            callback.from_user.id,
        )

    if (
        profile.partner_status
        == "approved"
    ):
        return await callback.answer(
            "Вы уже являетесь партнёром.",
            show_alert=True,
        )

    if pending is not None:
        return await callback.answer(
            "Заявка уже рассматривается.",
            show_alert=True,
        )

    await state.set_state(
        PartnerState.waiting_channel
    )

    await callback.message.answer(
        "<b>Отправьте свой канал или группу</b>\n\n"

        "Публичный ресурс:\n"
        "<code>@username</code>\n\n"

        "Приватный ресурс:\n"
        "<code>-1001234567890 "
        "https://t.me/+invite</code>",
        parse_mode="HTML",
    )

    await callback.answer()


@router.message(
    PartnerState.waiting_channel
)
async def receive_application(
    message: Message,
    state: FSMContext,
    bot: Bot,
):
    parts = (
        message.text or ""
    ).split()

    if not parts:
        return await message.answer(
            "❌ Отправьте ссылку или username."
        )

    if len(parts) == 1:
        target = parts[0].strip()

        if target.startswith(
            "https://t.me/"
        ):
            target = (
                "@"
                + target.split(
                    "t.me/",
                    1,
                )[1].split("?", 1)[0]
            )

        if not target.startswith("@"):
            return await message.answer(
                "❌ Неверный формат."
            )

        try:
            chat = await bot.get_chat(
                target
            )
        except Exception:
            return await message.answer(
                "❌ Бот не видит ресурс."
            )

        chat_id = chat.id
        link = (
            f"https://t.me/"
            f"{target.lstrip('@')}"
        )
    else:
        try:
            chat_id = int(
                parts[0]
            )
        except ValueError:
            return await message.answer(
                "❌ Неверный ID."
            )

        link = parts[1]

        try:
            chat = await bot.get_chat(
                chat_id
            )
        except Exception:
            return await message.answer(
                "❌ Бот не видит ресурс."
            )

    try:
        subscribers = (
            await bot.get_chat_member_count(
                chat_id
            )
        )
    except Exception:
        return await message.answer(
            "❌ Не удалось проверить подписчиков. "
            "Добавьте бота в администраторы."
        )

    if (
        subscribers
        < MIN_PARTNER_SUBSCRIBERS
    ):
        return await message.answer(
            "<b>❌ Критерий не выполнен</b>\n\n"
            f"Сейчас: <b>{subscribers}</b>\n"
            f"Нужно: "
            f"<b>{MIN_PARTNER_SUBSCRIBERS}</b>",
            parse_mode="HTML",
        )

    async with async_session() as session:
        application = PartnerApplication(
            user_id=message.from_user.id,
            channel_id=chat_id,
            channel_title=(
                chat.title
                or str(chat_id)
            ),
            channel_link=link,
            subscribers_count=subscribers,
            status="pending",
        )

        session.add(
            application
        )

        profile = await ensure_profile(
            session,
            message.from_user.id,
        )
        profile.partner_status = "pending"

        await session.commit()
        application_id = application.id

    await state.clear()

    await message.answer(
        "<b>✅ Заявка отправлена</b>\n\n"
        "Владелец рассмотрит её и пришлёт решение.",
        parse_mode="HTML",
    )

    if OWNER_ID <= 0:
        return

    try:
        await bot.send_message(
            OWNER_ID,
            (
                "<b>🤝 Новая заявка</b>\n\n"
                f"Пользователь: "
                f"<a href=\"tg://user?id="
                f"{message.from_user.id}\">"
                f"{escape(message.from_user.full_name)}</a>\n"
                f"Username: "
                f"<b>@{escape(message.from_user.username or 'нет')}</b>\n"
                f"ID: "
                f"<code>{message.from_user.id}</code>\n\n"
                f"Ресурс: "
                f"<b>{escape(chat.title or str(chat_id))}</b>\n"
                f"Подписчиков: "
                f"<b>{subscribers}</b>\n"
                f"Ссылка: "
                f"<code>{escape(link)}</code>"
            ),
            parse_mode="HTML",
            reply_markup=review_keyboard(
                application_id
            ),
            disable_web_page_preview=True,
        )
    except Exception:
        pass


@router.message(
    Command("заявки")
)
async def applications_command(
    message: Message,
):
    if not is_owner(
        message.from_user.id
    ):
        return

    async with async_session() as session:
        applications = (
            await session.execute(
                select(PartnerApplication)
                .where(
                    PartnerApplication.status
                    == "pending"
                )
                .order_by(
                    PartnerApplication.id.asc()
                )
            )
        ).scalars().all()

    if not applications:
        return await message.answer(
            "Новых заявок нет."
        )

    for application in applications:
        await message.answer(
            (
                "<b>🤝 Заявка на партнёрство</b>\n\n"
                f"ID: <code>{application.id}</code>\n"
                f"Пользователь: "
                f"<code>{application.user_id}</code>\n"
                f"Ресурс: "
                f"<b>{escape(application.channel_title)}</b>\n"
                f"Подписчиков: "
                f"<b>{application.subscribers_count}</b>\n"
                f"Ссылка: "
                f"<code>{escape(application.channel_link)}</code>"
            ),
            parse_mode="HTML",
            reply_markup=review_keyboard(
                application.id
            ),
            disable_web_page_preview=True,
        )


async def review_application(
    callback: CallbackQuery,
    application_id: int,
    approved: bool,
):
    async with async_session() as session:
        application = await session.scalar(
            select(PartnerApplication)
            .where(
                PartnerApplication.id
                == application_id
            )
            .with_for_update()
        )

        if (
            application is None
            or application.status
            != "pending"
        ):
            return await callback.answer(
                "Заявка уже обработана.",
                show_alert=True,
            )

        profile = await ensure_profile(
            session,
            application.user_id,
        )

        if approved:
            application.status = "approved"
            profile.partner_status = "approved"
            profile.level = PARTNER_LEVEL
            profile.partner_since = utcnow()
        else:
            application.status = "rejected"
            profile.partner_status = "regular"
            profile.level = calculate_level(
                profile.active_referrals
            )

        application.reviewed_by = (
            callback.from_user.id
        )
        application.reviewed_at = utcnow()

        user_id = application.user_id

        await session.commit()

    try:
        if approved:
            await callback.bot.send_message(
                user_id,
                (
                    "<b>🎉 Заявка одобрена!</b>\n\n"
                    f"Статус: "
                    f"<b>Партнёр — уровень "
                    f"{PARTNER_LEVEL}</b>\n"
                    f"Доход от трат: "
                    f"<b>{format_number(PARTNER_PERCENT)}%</b>"
                ),
                parse_mode="HTML",
            )
        else:
            await callback.bot.send_message(
                user_id,
                (
                    "<b>❌ Заявка отклонена</b>\n\n"
                    "Позже можно подать новую заявку."
                ),
                parse_mode="HTML",
            )
    except Exception:
        pass

    await callback.message.edit_reply_markup(
        reply_markup=None
    )

    await callback.answer(
        (
            "Партнёр одобрен."
            if approved
            else "Заявка отклонена."
        ),
        show_alert=True,
    )


@router.callback_query(
    F.data.startswith(
        "partner:approve:"
    )
)
async def approve_application(
    callback: CallbackQuery,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    application_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    await review_application(
        callback,
        application_id,
        True,
    )


@router.callback_query(
    F.data.startswith(
        "partner:reject:"
    )
)
async def reject_application(
    callback: CallbackQuery,
):
    if not is_owner(
        callback.from_user.id
    ):
        return await callback.answer(
            "Недостаточно прав.",
            show_alert=True,
        )

    application_id = int(
        callback.data.rsplit(
            ":",
            1,
        )[1]
    )

    await review_application(
        callback,
        application_id,
        False,
    )