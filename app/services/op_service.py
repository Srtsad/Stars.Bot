from __future__ import annotations

import asyncio
import re

from datetime import (
    datetime,
    timedelta,
    timezone,
)

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatPermissions

from sqlalchemy import select

from app.database.db import async_session
from app.database.op_models import (
    OPBotVerification,
    OPGroup,
    OPSource,
    OPWhitelist,
)


DURATION_RE = re.compile(
    r"^(?P<number>\d+)(?P<unit>[smhd])$"
)


# =========================================================
# TIME
# =========================================================

def utcnow() -> datetime:
    return datetime.now(
        timezone.utc
    )


def aware_datetime(
    value: datetime | None,
) -> datetime | None:
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(
            tzinfo=timezone.utc
        )

    return value


def parse_duration(
    value: str | None,
) -> timedelta | None:
    if not value:
        return None

    match = DURATION_RE.fullmatch(
        value.strip().lower()
    )

    if not match:
        return None

    number = int(
        match.group("number")
    )

    if number <= 0:
        return None

    unit = match.group("unit")

    if unit == "s":
        return timedelta(
            seconds=number
        )

    if unit == "m":
        return timedelta(
            minutes=number
        )

    if unit == "h":
        return timedelta(
            hours=number
        )

    if unit == "d":
        return timedelta(
            days=number
        )

    return None


# =========================================================
# USERNAME
# =========================================================

def normalize_username(
    value: str,
) -> str:
    value = value.strip()

    if value.startswith(
        "https://t.me/"
    ):
        value = value.split(
            "https://t.me/",
            1,
        )[1]

    elif value.startswith(
        "http://t.me/"
    ):
        value = value.split(
            "http://t.me/",
            1,
        )[1]

    elif value.startswith(
        "t.me/"
    ):
        value = value.split(
            "t.me/",
            1,
        )[1]

    value = value.split(
        "?",
        1,
    )[0]

    value = value.strip(
        "/"
    )

    if not value.startswith("@"):
        value = f"@{value}"

    return value


# =========================================================
# WHITELIST
# =========================================================

async def user_is_whitelisted(
    group_id: int,
    user_id: int,
) -> bool:
    async with async_session() as session:
        row = await session.scalar(
            select(
                OPWhitelist.id
            ).where(
                OPWhitelist.group_id
                == group_id,

                OPWhitelist.user_id
                == user_id,
            )
        )

        return row is not None


# =========================================================
# BOT RIGHTS
# =========================================================

async def bot_is_admin(
    bot: Bot,
    chat_id: int,
) -> bool:
    try:
        bot_info = await bot.get_me()

        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_info.id,
        )

        return member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
        }

    except Exception:
        return False


async def bot_has_required_group_rights(
    bot: Bot,
    chat_id: int,
) -> bool:
    try:
        bot_info = await bot.get_me()

        member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_info.id,
        )

        if (
            member.status
            == ChatMemberStatus.CREATOR
        ):
            return True

        if (
            member.status
            != ChatMemberStatus.ADMINISTRATOR
        ):
            return False

        can_delete = bool(
            getattr(
                member,
                "can_delete_messages",
                False,
            )
        )

        can_invite = bool(
            getattr(
                member,
                "can_invite_users",
                False,
            )
        )

        can_restrict = bool(
            getattr(
                member,
                "can_restrict_members",
                False,
            )
        )

        return (
            can_delete
            and can_invite
            and can_restrict
        )

    except Exception:
        return False


# =========================================================
# BOT TRANSITION CHECK
# =========================================================

async def bot_transition_is_verified(
    source_id: int,
    user_id: int,
) -> bool:
    async with async_session() as session:
        row = await session.scalar(
            select(
                OPBotVerification.id
            ).where(
                OPBotVerification.source_id
                == source_id,

                OPBotVerification.user_id
                == user_id,
            )
        )

        return row is not None


# =========================================================
# MEMBERSHIP CHECK
# =========================================================

async def membership_is_valid(
    bot: Bot,
    source: OPSource,
    user_id: int,
) -> bool:
    if not source.active:
        return True

    expires_at = aware_datetime(
        source.expires_at
    )

    if (
        expires_at is not None
        and expires_at <= utcnow()
    ):
        return True

    if source.source_type == "bot":
        return await bot_transition_is_verified(
            source_id=source.id,
            user_id=user_id,
        )

    if source.source_type not in {
        "public",
        "private",
        "invite",
    }:
        return False

    if source.source_chat_id is None:
        return False

    try:
        member = await bot.get_chat_member(
            chat_id=source.source_chat_id,
            user_id=user_id,
        )

        return member.status in {
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.CREATOR,
        }

    except Exception:
        return False


# =========================================================
# GET MISSING SOURCES
# =========================================================

async def get_missing_sources(
    bot: Bot,
    group: OPGroup,
    user_id: int,
) -> list[OPSource]:
    async with async_session() as session:
        sources = (
            await session.execute(
                select(OPSource)
                .where(
                    OPSource.group_id
                    == group.id,

                    OPSource.active.is_(True),
                )
                .order_by(
                    OPSource.id.asc()
                )
            )
        ).scalars().all()

    missing: list[OPSource] = []

    for source in sources:
        subscribed = await membership_is_valid(
            bot=bot,
            source=source,
            user_id=user_id,
        )

        if not subscribed:
            missing.append(
                source
            )

    return missing


# =========================================================
# MUTE / UNMUTE
# =========================================================

async def mute_user(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(
                can_send_messages=False,
                can_send_audios=False,
                can_send_documents=False,
                can_send_photos=False,
                can_send_videos=False,
                can_send_video_notes=False,
                can_send_voice_notes=False,
                can_send_polls=False,
                can_send_other_messages=False,
                can_add_web_page_previews=False,
                can_invite_users=False,
            ),
        )

        return True

    except Exception:
        return False


async def unmute_user(
    bot: Bot,
    chat_id: int,
    user_id: int,
) -> bool:
    try:
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
                can_invite_users=True,
            ),
        )

        return True

    except Exception:
        return False


# =========================================================
# DELETE MESSAGE LATER
# =========================================================

async def delete_message_later(
    bot: Bot,
    chat_id: int,
    message_id: int,
    delay_seconds: int,
):
    if delay_seconds <= 0:
        return

    await asyncio.sleep(
        delay_seconds
    )

    try:
        await bot.delete_message(
            chat_id=chat_id,
            message_id=message_id,
        )

    except Exception:
        pass