from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    ChatAdministratorRights,
    ReplyKeyboardRemove
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.database.db import async_session
from app.database.models import User, Task


router = Router()

TASK_PRICE = 50
TASK_REWARD = 0.25
TASK_HOURS = 24

CHANNEL_REQUEST_ID = 1001
CHAT_REQUEST_ID = 1002


class CreateTask(StatesGroup):
    waiting_chat = State()


def start_create_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Создать задание",
                    callback_data="start_create_task"
                )
            ]
        ]
    )


def type_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Чаты",
                    callback_data="create_task_type:chat"
                ),
                InlineKeyboardButton(
                    text="Каналы",
                    callback_data="create_task_type:channel"
                )
            ]
        ]
    )


def request_chat_kb(task_type: str):
    if task_type == "channel":
        return ReplyKeyboardMarkup(
            keyboard=[
                [
                    KeyboardButton(
                        text="Выбрать канал",
                        request_chat=KeyboardButtonRequestChat(
                            request_id=CHANNEL_REQUEST_ID,
                            chat_is_channel=True,
                            user_administrator_rights=ChatAdministratorRights(
                                is_anonymous=False,
                                can_manage_chat=True,
                                can_delete_messages=False,
                                can_manage_video_chats=False,
                                can_restrict_members=False,
                                can_promote_members=False,
                                can_change_info=False,
                                can_invite_users=True,
                                can_post_messages=True,
                                can_edit_messages=False,
                                can_pin_messages=False,
                                can_post_stories=False,
                                can_edit_stories=False,
                                can_delete_stories=False
                            ),
                            bot_administrator_rights=ChatAdministratorRights(
                                is_anonymous=False,
                                can_manage_chat=True,
                                can_delete_messages=False,
                                can_manage_video_chats=False,
                                can_restrict_members=False,
                                can_promote_members=False,
                                can_change_info=False,
                                can_invite_users=True,
                                can_post_messages=True,
                                can_edit_messages=False,
                                can_pin_messages=False,
                                can_post_stories=False,
                                can_edit_stories=False,
                                can_delete_stories=False
                            ),
                            bot_is_member=True
                        )
                    )
                ]
            ],
            resize_keyboard=True,
            one_time_keyboard=True
        )

    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="Выбрать чат",
                    request_chat=KeyboardButtonRequestChat(
                        request_id=CHAT_REQUEST_ID,
                        chat_is_channel=False,
                        bot_is_member=True
                    )
                )
            ]
        ],
        resize_keyboard=True,
        one_time_keyboard=True
    )


@router.callback_query(F.data == "create_task")
async def create_task_info(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        "💎 <b>Создать Задание</b>\n\n"
        "1. Назначь бота администратором канала\n"
        "2. Выдай право: «добавление подписчиков»\n"
        "3. Задание будет опубликовано на 24 часа\n"
        "4. Цена задания 50 звёзд\n\n"
        "Запрещенные тематики:\n"
        "SCAM в любом виде, Раздачи Звёзд, Конкурирующие тематики, NSFW.\n\n"
        "Отменить — /cancel",
        parse_mode="HTML",
        reply_markup=start_create_kb()
    )

    await callback.answer()


@router.callback_query(F.data == "start_create_task")
async def start_create_task(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = result.scalar_one_or_none()

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    if (user.ad_balance or 0) < TASK_PRICE:
        return await callback.answer(
            f"Недостаточно звёзд.\n\nНужно: {TASK_PRICE}⭐\nВаш баланс: {user.ad_balance or 0}⭐",
            show_alert=True
        )

    await callback.message.answer(
        "Выбери, где нужно создать задание:",
        reply_markup=type_kb()
    )

    await callback.answer()


@router.callback_query(F.data.startswith("create_task_type:"))
async def choose_task_type(callback: CallbackQuery, state: FSMContext):
    task_type = callback.data.split(":")[1]

    await state.update_data(task_type=task_type)
    await state.set_state(CreateTask.waiting_chat)

    if task_type == "channel":
        text = (
            "Выбери свой канал через кнопку ниже.\n\n"
            "Важно: бот должен быть администратором и иметь право "
            "«добавление подписчиков»."
        )
    else:
        text = (
            "Выбери свой чат через кнопку ниже.\n\n"
            "Важно: бот должен быть администратором и иметь право "
            "«добавление подписчиков»."
        )

    await callback.message.answer(
        text,
        reply_markup=request_chat_kb(task_type)
    )

    await callback.answer()


@router.message(CreateTask.waiting_chat)
async def receive_chat(message: Message, state: FSMContext):
    if not message.chat_shared:
        return await message.answer(
            "Нажми кнопку выбора канала/чата снизу.",
            reply_markup=ReplyKeyboardRemove()
        )

    data = await state.get_data()
    task_type = data.get("task_type")

    chat_id = message.chat_shared.chat_id

    if task_type == "channel" and message.chat_shared.request_id != CHANNEL_REQUEST_ID:
        return await message.answer("Выбери именно канал.")

    if task_type == "chat" and message.chat_shared.request_id != CHAT_REQUEST_ID:
        return await message.answer("Выбери именно чат.")

    try:
        chat = await message.bot.get_chat(chat_id)

        bot_info = await message.bot.get_me()

        bot_member = await message.bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_info.id
        )

        if bot_member.status not in ("administrator", "creator"):
            await state.clear()
            return await message.answer(
                "Бот не является администратором этого канала/чата.",
                reply_markup=ReplyKeyboardRemove()
            )

        if bot_member.status == "administrator" and not bot_member.can_invite_users:
            await state.clear()
            return await message.answer(
                "У бота нет права «добавление подписчиков».",
                reply_markup=ReplyKeyboardRemove()
            )

        if getattr(chat, "username", None):
            invite_link = f"https://t.me/{chat.username}"
        else:
            link = await message.bot.create_chat_invite_link(
                chat_id=chat_id,
                name="Task invite link",
                creates_join_request=False
            )
            invite_link = link.invite_link

    except (TelegramBadRequest, TelegramForbiddenError):
        await state.clear()
        return await message.answer(
            "Не удалось проверить канал/чат.\n\n"
            "Проверь, что бот добавлен в администраторы и ему выдано право "
            "«добавление подписчиков».",
            reply_markup=ReplyKeyboardRemove()
        )

    async with async_session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()

        if user is None:
            await state.clear()
            return await message.answer(
                "Пользователь не найден.",
                reply_markup=ReplyKeyboardRemove()
            )

        if (user.ad_balance or 0) < TASK_PRICE:
            await state.clear()
            return await message.answer(
                f"Недостаточно звёзд.\n\nНужно: {TASK_PRICE}⭐\n"
                f"Ваш баланс: {user.ad_balance or 0}⭐",
                reply_markup=ReplyKeyboardRemove()
            )

        user.ad_balance -= TASK_PRICE

        task_data = {
            "owner_id": message.from_user.id,
            "title": chat.title or f"Задание {chat_id}",
            "chat_id": chat_id,
            "invite_link": invite_link,
            "channel_title": chat.title or f"Чат {chat_id}",
            "channel_username": getattr(chat, "username", None),
            "reward": TASK_REWARD,
            "max_users": 200,
            "completed_users": 0,
            "status": "active",
            "total_budget": TASK_PRICE,
            "spent_budget": 0,
            "duration_hours": TASK_HOURS,
            "expires_at": datetime.now(timezone.utc) + timedelta(hours=TASK_HOURS)
        }

        allowed_columns = set(Task.__table__.columns.keys())
        task_data = {
            key: value
            for key, value in task_data.items()
            if key in allowed_columns
        }

        task = Task(**task_data)

        session.add(task)
        await session.commit()

    await state.clear()

    await message.answer(
        "Задание опубликовано.\n\n"
        f"Канал/чат: {chat.title}\n"
        f"Цена: {TASK_PRICE}⭐\n"
        f"Вознаграждение пользователю: +{TASK_REWARD}⭐\n"
        f"Срок: {TASK_HOURS} часа",
        reply_markup=ReplyKeyboardRemove()
    )


@router.message(F.text == "/cancel")
async def cancel_create_task(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Создание задания отменено.",
        reply_markup=ReplyKeyboardRemove()
    )