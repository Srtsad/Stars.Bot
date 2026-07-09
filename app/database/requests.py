from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import User, Subscription, BotLink, JoinRequest


# ================= USERS =================

async def add_user(session: AsyncSession, telegram_id: int, username: str | None, full_name: str):
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    user = result.scalar_one_or_none()

    if user:
        return user

    user = User(
        telegram_id=telegram_id,
        username=username,
        full_name=full_name
    )

    session.add(user)
    await session.commit()
    return user


async def get_user(session: AsyncSession, telegram_id: int):
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    return result.scalar_one_or_none()


# ================= SUBSCRIPTIONS =================

async def add_subscription(session: AsyncSession, chat_id: int, title: str, link: str | None, type_: str):
    sub = Subscription(
        chat_id=chat_id,
        title=title,
        invite_link=link,
        type=type_
    )

    session.add(sub)
    await session.commit()
    return sub


async def get_subscriptions(session: AsyncSession):
    result = await session.execute(select(Subscription))
    return result.scalars().all()


async def delete_subscription(session: AsyncSession, chat_id: int):
    await session.execute(
        delete(Subscription).where(Subscription.chat_id == chat_id)
    )
    await session.commit()


# ================= BOT LINKS =================

async def add_bot(session: AsyncSession, username: str, link: str):
    bot = BotLink(username=username, link=link)
    session.add(bot)
    await session.commit()
    return bot


async def get_bots(session: AsyncSession):
    result = await session.execute(select(BotLink))
    return result.scalars().all()


# ================= JOIN REQUESTS =================

async def add_join_request(session: AsyncSession, user_id: int, chat_id: int):
    req = JoinRequest(
        user_id=user_id,
        chat_id=chat_id,
        status="pending"
    )

    session.add(req)
    await session.commit()
    return req


async def get_user_requests(session: AsyncSession, user_id: int):
    result = await session.execute(
        select(JoinRequest).where(JoinRequest.user_id == user_id)
    )
    return result.scalars().all()


async def mark_request_approved(session: AsyncSession, user_id: int, chat_id: int):
    result = await session.execute(
        select(JoinRequest).where(
            JoinRequest.user_id == user_id,
            JoinRequest.chat_id == chat_id
        )
    )

    req = result.scalar_one_or_none()

    if req:
        req.status = "approved"
        await session.commit()