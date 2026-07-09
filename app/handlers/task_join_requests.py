from aiogram import Router
from aiogram.types import ChatJoinRequest
from sqlalchemy import select

from app.database.db import async_session
from app.database.models import Task

router = Router()


@router.chat_join_request()
async def approve_task_join_request(request: ChatJoinRequest):
    chat_id = request.chat.id
    user_id = request.from_user.id

    async with async_session() as session:
        result = await session.execute(
            select(Task).where(
                Task.chat_id == chat_id,
                Task.status == "active"
            )
        )
        task = result.scalar_one_or_none()

    if not task:
        return

    try:
        await request.approve()
        print(f"Заявка одобрена: user={user_id}, chat={chat_id}")
    except Exception as e:
        print("Ошибка одобрения заявки:", e)