from datetime import datetime, timezone
from decimal import Decimal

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
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError
)

from sqlalchemy import select

from app.database.db import async_session
from app.database.models import User, CoinTask


router = Router()


# =========================
# НАСТРОЙКИ
# =========================

MIN_COIN_REWARD = 700
MAX_COIN_REWARD = 3000

CHANNEL_REQUEST_ID = 2001
CHAT_REQUEST_ID = 2002


# =========================
# СОСТОЯНИЯ
# =========================

class CreateCoinTask(StatesGroup):
    waiting_reward = State()
    waiting_users = State()
    waiting_chat = State()


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def now_utc():
    return datetime.now(timezone.utc)


def format_coins(value):
    value = Decimal(str(value or 0))

    if value == value.to_integral():
        return str(int(value))

    return format(value.normalize(), "f")


# =========================
# КНОПКА СОЗДАНИЯ
# =========================

def start_create_coin_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Создать задание",
                    callback_data="start_create_coin_task"
                )
            ]
        ]
    )


# =========================
# ВЫБОР ТИПА
# =========================

def coin_task_type_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Чаты",
                    callback_data="coin_task_type:chat"
                ),
                InlineKeyboardButton(
                    text="Каналы",
                    callback_data="coin_task_type:channel"
                )
            ]
        ]
    )


# =========================
# ВЫБОР КАНАЛА ИЛИ ЧАТА
# =========================

def request_coin_chat_kb(task_type: str):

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


# =========================
# ИНФОРМАЦИЯ О СОЗДАНИИ
# =========================

@router.callback_query(F.data == "create_coin_task")
async def create_coin_task_info(
    callback: CallbackQuery,
    state: FSMContext
):
    await state.clear()

    await callback.message.answer(
        "<b>Создание задания за Coins</b>\n\n"

        "1. Выберите награду за одного подписчика\n"
        f"2. Минимальная награда: <b>{MIN_COIN_REWARD} coins</b>\n"
        f"3. Максимальная награда: <b>{MAX_COIN_REWARD} coins</b>\n"
        "4. Укажите необходимое количество подписчиков\n"
        "5. Добавьте бота администратором канала или чата\n"
        "6. Выдайте боту право «добавление подписчиков»\n\n"

        "Общая стоимость рассчитывается так:\n"
        "<code>награда × количество подписчиков</code>\n\n"

        "Награда начисляется исполнителю сразу.\n"
        "Подписка проверяется в течение 7 дней.\n"
        "Если исполнитель отпишется, Coins будут списаны обратно.\n\n"

        "Чем выше награда, тем выше задание будет находиться "
        "в списке заданий.\n\n"

        "Запрещенные тематики:\n"
        "SCAM, раздачи Stars, конкурирующие проекты и NSFW.\n\n"

        "Отменить создание — /cancel_coin_task",

        parse_mode="HTML",
        reply_markup=start_create_coin_kb()
    )

    await callback.answer()


# =========================
# НАЧАЛО СОЗДАНИЯ
# =========================

@router.callback_query(F.data == "start_create_coin_task")
async def start_create_coin_task(
    callback: CallbackQuery,
    state: FSMContext
):
    await state.clear()

    async with async_session() as session:
        result = await session.execute(
            select(User).where(
                User.telegram_id == callback.from_user.id
            )
        )

        user = result.scalar_one_or_none()

    if user is None:
        return await callback.answer(
            "Пользователь не найден.",
            show_alert=True
        )

    coin_balance = Decimal(str(user.coin_balance or 0))

    if coin_balance < Decimal(str(MIN_COIN_REWARD)):
        return await callback.answer(
            "Недостаточно Coins для создания задания.\n\n"
            f"Минимально нужно: {MIN_COIN_REWARD} coins\n"
            f"Ваш баланс: {format_coins(coin_balance)} coins",
            show_alert=True
        )

    await state.set_state(
        CreateCoinTask.waiting_reward
    )

    await callback.message.answer(
        "<b>Введите награду за одного подписчика</b>\n\n"
        f"Минимум: <b>{MIN_COIN_REWARD} coins</b>\n"
        f"Максимум: <b>{MAX_COIN_REWARD} coins</b>\n\n"
        f"Ваш баланс: <b>{format_coins(coin_balance)} coins</b>\n\n"
        "Введите только число:",

        parse_mode="HTML"
    )

    await callback.answer()


# =========================
# ПОЛУЧАЕМ НАГРАДУ
# =========================

@router.message(CreateCoinTask.waiting_reward)
async def receive_coin_reward(
    message: Message,
    state: FSMContext
):
    if not message.text:
        return await message.answer(
            "Введите награду числом."
        )

    try:
        reward = int(
            message.text.strip()
        )

    except (TypeError, ValueError):
        return await message.answer(
            "Введите целое число.\n\n"
            f"Например: <code>{MIN_COIN_REWARD}</code>",
            parse_mode="HTML"
        )

    if reward < MIN_COIN_REWARD:
        return await message.answer(
            f"Минимальная награда — {MIN_COIN_REWARD} coins."
        )

    if reward > MAX_COIN_REWARD:
        return await message.answer(
            f"Максимальная награда — {MAX_COIN_REWARD} coins."
        )

    await state.update_data(
        reward=reward
    )

    await state.set_state(
        CreateCoinTask.waiting_users
    )

    await message.answer(
        "<b>Введите количество подписчиков</b>\n\n"
        "Минимум: <b>1</b>\n\n"
        "Например: <code>10</code>",

        parse_mode="HTML"
    )


# =========================
# ПОЛУЧАЕМ КОЛИЧЕСТВО
# =========================

@router.message(CreateCoinTask.waiting_users)
async def receive_coin_users(
    message: Message,
    state: FSMContext
):
    if not message.text:
        return await message.answer(
            "Введите количество подписчиков числом."
        )

    try:
        max_users = int(
            message.text.strip()
        )

    except (TypeError, ValueError):
        return await message.answer(
            "Введите целое число.\n\n"
            "Например: <code>10</code>",
            parse_mode="HTML"
        )

    if max_users < 1:
        return await message.answer(
            "Количество подписчиков должно быть не меньше 1."
        )

    data = await state.get_data()

    reward = int(
        data.get("reward", 0)
    )

    if reward < MIN_COIN_REWARD or reward > MAX_COIN_REWARD:
        await state.clear()

        return await message.answer(
            "Данные создания задания потеряны.\n"
            "Начните создание заново."
        )

    total_cost = Decimal(reward) * Decimal(max_users)

    async with async_session() as session:
        result = await session.execute(
            select(User).where(
                User.telegram_id == message.from_user.id
            )
        )

        user = result.scalar_one_or_none()

    if user is None:
        await state.clear()

        return await message.answer(
            "Пользователь не найден."
        )

    coin_balance = Decimal(
        str(user.coin_balance or 0)
    )

    if coin_balance < total_cost:
        return await message.answer(
            "<b>Недостаточно Coins</b>\n\n"

            f"Награда за выполнение: "
            f"<b>{format_coins(reward)} coins</b>\n"

            f"Количество подписчиков: "
            f"<b>{max_users}</b>\n"

            f"Нужно: "
            f"<b>{format_coins(total_cost)} coins</b>\n"

            f"Ваш баланс: "
            f"<b>{format_coins(coin_balance)} coins</b>\n\n"

            "Введите меньшее количество подписчиков:",

            parse_mode="HTML"
        )

    await state.update_data(
        max_users=max_users,
        total_cost=str(total_cost)
    )

    await message.answer(
        "<b>Проверьте данные</b>\n\n"

        f"Награда за выполнение: "
        f"<b>{format_coins(reward)} coins</b>\n"

        f"Количество подписчиков: "
        f"<b>{max_users}</b>\n"

        f"Общая стоимость: "
        f"<b>{format_coins(total_cost)} coins</b>\n\n"

        "Теперь выберите, где нужно создать задание:",

        parse_mode="HTML",
        reply_markup=coin_task_type_kb()
    )


# =========================
# ВЫБОР ТИПА ЗАДАНИЯ
# =========================

@router.callback_query(
    F.data.startswith("coin_task_type:")
)
async def choose_coin_task_type(
    callback: CallbackQuery,
    state: FSMContext
):
    data = await state.get_data()

    reward = data.get("reward")
    max_users = data.get("max_users")
    total_cost = data.get("total_cost")

    if reward is None or max_users is None or total_cost is None:
        await state.clear()

        return await callback.answer(
            "Создание задания устарело. Начните заново.",
            show_alert=True
        )

    try:
        task_type = callback.data.split(
            ":",
            maxsplit=1
        )[1]

    except IndexError:
        return await callback.answer(
            "Не удалось определить тип задания.",
            show_alert=True
        )

    if task_type not in (
        "channel",
        "chat"
    ):
        return await callback.answer(
            "Неизвестный тип задания.",
            show_alert=True
        )

    await state.update_data(
        task_type=task_type
    )

    await state.set_state(
        CreateCoinTask.waiting_chat
    )

    if task_type == "channel":
        text = (
            "<b>Выберите канал</b>\n\n"
            "Нажмите кнопку снизу и выберите свой канал.\n\n"
            "Важно: бот должен быть администратором канала "
            "и иметь право «добавление подписчиков»."
        )

    else:
        text = (
            "<b>Выберите чат</b>\n\n"
            "Нажмите кнопку снизу и выберите свой чат.\n\n"
            "Важно: бот должен быть администратором чата "
            "и иметь право «добавление подписчиков»."
        )

    await callback.message.answer(
        text,
        parse_mode="HTML",
        reply_markup=request_coin_chat_kb(
            task_type
        )
    )

    await callback.answer()


# =========================
# ПОЛУЧАЕМ КАНАЛ ИЛИ ЧАТ
# =========================

@router.message(CreateCoinTask.waiting_chat)
async def receive_coin_chat(
    message: Message,
    state: FSMContext
):
    if not message.chat_shared:
        data = await state.get_data()

        task_type = data.get(
            "task_type",
            "channel"
        )

        return await message.answer(
            "Нажмите кнопку выбора канала или чата снизу.",
            reply_markup=request_coin_chat_kb(
                task_type
            )
        )

    data = await state.get_data()

    task_type = data.get("task_type")
    reward = int(data.get("reward", 0))
    max_users = int(data.get("max_users", 0))

    try:
        total_cost = Decimal(
            str(data.get("total_cost", 0))
        )

    except Exception:
        total_cost = Decimal("0")

    if (
        task_type not in ("channel", "chat")
        or reward < MIN_COIN_REWARD
        or reward > MAX_COIN_REWARD
        or max_users < 1
        or total_cost <= 0
    ):
        await state.clear()

        return await message.answer(
            "Данные создания задания потеряны.\n"
            "Начните создание заново.",
            reply_markup=ReplyKeyboardRemove()
        )

    request_id = message.chat_shared.request_id

    if (
        task_type == "channel"
        and request_id != CHANNEL_REQUEST_ID
    ):
        return await message.answer(
            "Выберите именно канал.",
            reply_markup=request_coin_chat_kb(
                "channel"
            )
        )

    if (
        task_type == "chat"
        and request_id != CHAT_REQUEST_ID
    ):
        return await message.answer(
            "Выберите именно чат.",
            reply_markup=request_coin_chat_kb(
                "chat"
            )
        )

    chat_id = message.chat_shared.chat_id

    try:
        chat = await message.bot.get_chat(
            chat_id
        )

        bot_info = await message.bot.get_me()

        bot_member = await message.bot.get_chat_member(
            chat_id=chat_id,
            user_id=bot_info.id
        )

        if bot_member.status not in (
            "administrator",
            "creator"
        ):
            await state.clear()

            return await message.answer(
                "Бот не является администратором "
                "этого канала или чата.",
                reply_markup=ReplyKeyboardRemove()
            )

        if (
            bot_member.status == "administrator"
            and not getattr(
                bot_member,
                "can_invite_users",
                False
            )
        ):
            await state.clear()

            return await message.answer(
                "У бота нет права «добавление подписчиков».",
                reply_markup=ReplyKeyboardRemove()
            )

        channel_username = getattr(
            chat,
            "username",
            None
        )

        if channel_username:
            invite_link = (
                f"https://t.me/{channel_username}"
            )

        else:
            invite = await message.bot.create_chat_invite_link(
                chat_id=chat_id,
                name="Coin task invite link",
                creates_join_request=False
            )

            invite_link = invite.invite_link

    except TelegramForbiddenError:
        await state.clear()

        return await message.answer(
            "Бот не имеет доступа к этому каналу или чату.\n\n"
            "Добавьте бота в администраторы и выдайте право "
            "«добавление подписчиков».",
            reply_markup=ReplyKeyboardRemove()
        )

    except TelegramBadRequest as error:
        await state.clear()

        return await message.answer(
            "Не удалось проверить канал или чат.\n\n"
            "Проверьте, что бот добавлен в администраторы "
            "и ему выдано право «добавление подписчиков».\n\n"
            f"Ошибка Telegram: <code>{error.message}</code>",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove()
        )

    except Exception:
        await state.clear()

        return await message.answer(
            "Произошла ошибка при проверке канала или чата.",
            reply_markup=ReplyKeyboardRemove()
        )

    chat_title = (
        getattr(chat, "title", None)
        or f"Задание {chat_id}"
    )

    async with async_session() as session:

        try:
            result = await session.execute(
                select(User)
                .where(
                    User.telegram_id == message.from_user.id
                )
                .with_for_update()
            )

            user = result.scalar_one_or_none()

            if user is None:
                await session.rollback()
                await state.clear()

                return await message.answer(
                    "Пользователь не найден.",
                    reply_markup=ReplyKeyboardRemove()
                )

            coin_balance = Decimal(
                str(user.coin_balance or 0)
            )

            if coin_balance < total_cost:
                await session.rollback()
                await state.clear()

                return await message.answer(
                    "<b>Недостаточно Coins</b>\n\n"
                    f"Нужно: <b>{format_coins(total_cost)} coins</b>\n"
                    f"Ваш баланс: "
                    f"<b>{format_coins(coin_balance)} coins</b>\n\n"
                    "Coins не были списаны.",

                    parse_mode="HTML",
                    reply_markup=ReplyKeyboardRemove()
                )

            existing_task_result = await session.execute(
                select(CoinTask).where(
                    CoinTask.owner_id == message.from_user.id,
                    CoinTask.chat_id == chat_id,
                    CoinTask.status.in_(
                        (
                            "active",
                            "paused"
                        )
                    )
                )
            )

            existing_task = (
                existing_task_result
                .scalars()
                .first()
            )

            if existing_task is not None:
                await session.rollback()
                await state.clear()

                return await message.answer(
                    "У вас уже есть активное или приостановленное "
                    "Coin-задание для этого канала или чата.",
                    reply_markup=ReplyKeyboardRemove()
                )

            user.coin_balance = (
                coin_balance - total_cost
            )

            task_data = {
                "owner_id": message.from_user.id,

                "title": chat_title,

                "chat_id": chat_id,

                "invite_link": invite_link,

                "channel_title": chat_title,

                "channel_username": channel_username,

                "task_type": task_type,

                "reward": Decimal(str(reward)),

                "max_users": max_users,

                "completed_users": 0,

                "status": "active",

                "total_budget": total_cost,

                "spent_budget": Decimal("0"),

                "created_at": now_utc()
            }

            allowed_columns = set(
                CoinTask.__table__.columns.keys()
            )

            filtered_task_data = {
                key: value
                for key, value in task_data.items()
                if key in allowed_columns
            }

            coin_task = CoinTask(
                **filtered_task_data
            )

            session.add(
                coin_task
            )

            await session.commit()

        except Exception:
            await session.rollback()
            await state.clear()

            return await message.answer(
                "Не удалось создать Coin-задание.\n\n"
                "Coins не были списаны. Проверьте модели базы данных.",
                reply_markup=ReplyKeyboardRemove()
            )

    await state.clear()

    await message.answer(
        "<b>Coin-задание опубликовано</b>\n\n"

        f"Канал или чат: <b>{chat_title}</b>\n"

        f"Награда за выполнение: "
        f"<b>{format_coins(reward)} coins</b>\n"

        f"Количество подписчиков: "
        f"<b>{max_users}</b>\n"

        f"Общий бюджет: "
        f"<b>{format_coins(total_cost)} coins</b>\n"

        f"Остаток Coin-баланса: "
        f"<b>{format_coins(coin_balance - total_cost)} coins</b>\n\n"

        "Задание появилось в списке заданий.\n"
        "Чем выше награда, тем выше оно будет находиться в ленте.",

        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove()
    )


# =========================
# ОТМЕНА
# =========================

@router.message(F.text == "/cancel_coin_task")
async def cancel_create_coin_task(
    message: Message,
    state: FSMContext
):
    current_state = await state.get_state()

    if current_state is None:
        return await message.answer(
            "Сейчас вы не создаете Coin-задание."
        )

    await state.clear()

    await message.answer(
        "Создание Coin-задания отменено.",
        reply_markup=ReplyKeyboardRemove()
    )