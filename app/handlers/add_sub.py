from aiogram import Router
from aiogram.types import ChatJoinRequest

from app.config import MANDATORY_CHAT_ID

router = Router()


@router.chat_join_request()
async def handle_join_request(request: ChatJoinRequest):

    # только обязательный канал
    if request.chat.id != MANDATORY_CHAT_ID:
        return

    try:
        await request.approve()
    except Exception:
        pass

    print(f"📥 JOIN APPROVED: user={request.from_user.id} chat={request.chat.id}")