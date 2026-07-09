from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select

from app.config import ADMINS
from app.database.db import async_session
from app.database.models import Subscription, BotLink
from app.database.requests import add_subscription, delete_subscription, add_bot

router = Router()

# ---------------- MEMORY ----------------
pending_private = {}


# ---------------- ADMIN CHECK ----------------
def is_admin(user_id: int) -> bool:
    return user_id in ADMINS


# ---------------- SAFE EDIT ----------------
async def safe_edit(message: Message, text: str, kb=None):
    try:
        await message.edit_text(text=text, reply_markup=kb)
    except:
        pass


# ---------------- CHECK EXIST ----------------
async def subscription_exists(session, chat_id: int):
    result = await session.execute(
        select(Subscription).where(Subscription.chat_id == chat_id)
    )
    return result.scalars().first()


# ---------------- ADMIN PANEL ----------------
@router.message(F.text == "/admin")
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("Нет доступа")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Добавить канал/чат", callback_data="add_sub")],
        [InlineKeyboardButton(text="Боты", callback_data="admin_bots")],
        [InlineKeyboardButton(text="Список", callback_data="list_all")]
    ])

    await message.answer("Админ панель", reply_markup=kb)


# ================= LIST ALL SUBS =================
@router.callback_query(F.data == "list_all")
async def list_all(call: CallbackQuery):
    async with async_session() as session:
        result = await session.execute(select(Subscription))
        subs = result.scalars().all()

    if not subs:
        return await safe_edit(call.message, "Нет каналов")

    text = "Список каналов:\n\n"
    kb = []

    for sub in subs:
        text += f"{sub.title} ({sub.chat_id})\n"

        kb.append([
            InlineKeyboardButton(
                text=f"Удалить {sub.title}",
                callback_data=f"del_sub:{sub.chat_id}"
            )
        ])

    await safe_edit(call.message, text, InlineKeyboardMarkup(inline_keyboard=kb))


# ---------------- DELETE ----------------
@router.callback_query(F.data.startswith("del_sub:"))
async def delete_sub(call: CallbackQuery):
    chat_id = int(call.data.split(":")[1])

    async with async_session() as session:
        await delete_subscription(session, chat_id)

    await call.answer("Удалено", show_alert=False)


# ================= ADD SUB START =================
@router.callback_query(F.data == "add_sub")
async def add_sub(call: CallbackQuery):
    await safe_edit(
        call.message,
        "Отправь:\n"
        "- @username или https://t.me/link (публичный)\n"
        "- -1001234567890 (приватный чат/канал)"
    )

# ================= MAIN INPUT HANDLER =================
@router.message(F.text)
async def handle_sub(message: Message):
    if not is_admin(message.from_user.id):
        return

    text = message.text.strip()

    async with async_session() as session:

        # ---------------- BOT LINK ----------------
        if (
            text.startswith("https://t.me/")
            and "bot" in text.lower()
            and message.from_user.id not in pending_private
        ):
            username = (
                text.replace("https://t.me/", "")
                .replace("@", "")
                .strip("/")
            )

            exists = await session.execute(
                select(BotLink).where(BotLink.username == username)
            )

            if exists.scalar():
                return await message.answer("Этот бот уже добавлен")

            await add_bot(
                session=session,
                username=username,
                link=text
            )

            return await message.answer(f"✅ Бот @{username} добавлен")

        # ---------------- PRIVATE ID ----------------
        if text.startswith("-100"):
            chat_id = int(text)

            exists = await subscription_exists(session, chat_id)
            if exists:
                return await message.answer("Уже добавлено")

            chat = await message.bot.get_chat(chat_id)

            pending_private[message.from_user.id] = {
                "chat_id": chat_id,
                "title": chat.title
            }

            return await message.answer("Отправь invite ссылку (t.me/+xxxx)")

        # ---------------- PRIVATE LINK ----------------
        if "t.me/+" in text or "joinchat" in text:

            if message.from_user.id not in pending_private:
                return await message.answer("Сначала отправь ID")

            pending_private[message.from_user.id]["link"] = text
            return await message.answer("Теперь отправь название кнопки")

        # ---------------- PRIVATE TITLE ----------------
        if message.from_user.id in pending_private:
            data = pending_private[message.from_user.id]

            if "link" in data:

                exists = await subscription_exists(session, data["chat_id"])
                if exists:
                    pending_private.pop(message.from_user.id, None)
                    return await message.answer("Уже есть")

                await add_subscription(
                    session,
                    chat_id=data["chat_id"],
                    title=text,
                    link=data["link"],
                    type_="channel"
                )

                pending_private.pop(message.from_user.id, None)
                return await message.answer("Приватный канал добавлен")

        # ---------------- PUBLIC CHANNEL ----------------
        if text.startswith("https://t.me/") or text.startswith("@"):

            username = (
                text.replace("https://t.me/", "")
                .replace("@", "")
                .strip("/")
            )

            try:
                chat = await message.bot.get_chat(f"@{username}")
            except Exception:
                return await message.answer("Канал не найден")

            exists = await subscription_exists(session, chat.id)
            if exists:
                return await message.answer("Уже добавлено")

            await add_subscription(
                session,
                chat_id=chat.id,
                title=chat.title or username,
                link=text,
                type_="channel"
            )

            return await message.answer("Публичный канал добавлен")
# ================= BOTS =================
@router.callback_query(F.data == "admin_bots")
async def bots(call: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Добавить бота", callback_data="add_bot")],
        [InlineKeyboardButton(text="Назад в список", callback_data="list_bots")]
    ])

    await safe_edit(call.message, "Боты", kb)


# ---------------- ADD BOT ----------------
@router.callback_query(F.data == "add_bot")
async def add_bot_hint(call: CallbackQuery):
    await safe_edit(call.message, "Отправь ссылку на бота")

# ---------------- BOT LIST ----------------
@router.callback_query(F.data == "list_bots")
async def list_bots(call: CallbackQuery):
    async with async_session() as session:
        result = await session.execute(select(BotLink))
        bots = result.scalars().all()

    if not bots:
        return await safe_edit(call.message, "Нет ботов")

    text = "Боты:\n\n"
    kb = []

    for bot in bots:
        text += f"{bot.username}\n"
        kb.append([
            InlineKeyboardButton(text=f"Удалить {bot.username}", callback_data=f"del_bot:{bot.username}")
        ])

    kb.append([InlineKeyboardButton(text="Назад", callback_data="admin_bots")])

    await safe_edit(call.message, text, InlineKeyboardMarkup(inline_keyboard=kb))


# ---------------- DELETE BOT ----------------
@router.callback_query(F.data.startswith("del_bot:"))
async def delete_bot(call: CallbackQuery):
    username = call.data.split(":")[1]

    async with async_session() as session:
        await session.execute(
            BotLink.__table__.delete().where(BotLink.username == username)
        )
        await session.commit()

    await call.answer("Бот удалён")