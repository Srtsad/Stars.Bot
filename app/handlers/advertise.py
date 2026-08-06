from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.exceptions import TelegramBadRequest


router = Router()


# =========================
# КЛАВИАТУРА ВЫБОРА РЕКЛАМЫ
# =========================

def advertise_kb():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Реклама за Stars",
                    callback_data="create_task"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Реклама за Coins",
                    callback_data="create_coin_task"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад",
                    callback_data="cabinet"
                )
            ]
        ]
    )


# =========================
# МЕНЮ СОЗДАНИЯ ЗАДАНИЯ
# =========================

@router.callback_query(F.data == "advertise")
async def advertise_menu(callback: CallbackQuery):
    text = (
        "<b>Выберите способ рекламирования</b>\n\n"

        "<b>Реклама за Stars</b>\n"
        "Создание стандартного задания за Telegram Stars.\n\n"

        "<b>Реклама за Coins</b>\n"
        "Создание задания за внутреннюю валюту Coins.\n"
        "Награда за выполнение: от <b>700</b> до "
        "<b>3000 Coins</b>.\n\n"

        "Чем выше награда в Coins, тем выше задание "
        "будет находиться в списке."
    )

    try:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=advertise_kb()
        )

    except TelegramBadRequest:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=advertise_kb()
        )

    await callback.answer()


# =========================
# НАЗАД
# =========================

@router.callback_query(F.data == "advertise_back")
async def advertise_back(callback: CallbackQuery):
    try:
        await callback.message.delete()
    except TelegramBadRequest:
        pass

    await callback.answer()