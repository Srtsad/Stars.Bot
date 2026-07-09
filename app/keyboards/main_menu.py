from aiogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
)


# =========================
# ОСНОВНОЕ МЕНЮ
# =========================
main_menu = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Заработать звёзды",style="success",icon_custom_emoji_id="5951762148886582569",),
            KeyboardButton(text="Вывести звёзды",style="success",icon_custom_emoji_id="4972482444025398275",),
        ],
        [
            KeyboardButton(text="Задания",icon_custom_emoji_id="5132131004097496494",),
            KeyboardButton(text="Бонус и игры",icon_custom_emoji_id="5104986024807760966",),
        ],
        [
            KeyboardButton(text="Кабинет",style="primary",icon_custom_emoji_id="5008457489528652800",),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,   # скрыть после нажатия (если клиент Telegram это поддержит)
    is_persistent=False,       # не закреплять клавиатуру
    input_field_placeholder="Выберите действие..."
)


def get_main_menu():
    return main_menu


def hide_main_menu():
    return ReplyKeyboardRemove(remove_keyboard=True)