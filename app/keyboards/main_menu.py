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
            KeyboardButton(text="Кабинет",icon_custom_emoji_id="5141235192303716159",),
            KeyboardButton(text="Задания",style="primary",icon_custom_emoji_id="5141338778324961111",),
            KeyboardButton(text="Партнёрство",icon_custom_emoji_id="5141143121089791579",),
        ],
        [
            KeyboardButton(text="Чеки",icon_custom_emoji_id="5139130473645082287",),
            KeyboardButton(text="ОП(Проверка подписки)",icon_custom_emoji_id="5138880519433357759",),

        ],
        [
            KeyboardButton(text="Бонус и игры",style="primary",icon_custom_emoji_id="5140938757955913354",),
            KeyboardButton(text="Вывести звёзды",style="primary",icon_custom_emoji_id="5138630908819015371",),
        ],
        [
           # KeyboardButton(text="Инструкция",style="primary",icon_custom_emoji_id="5138676396817647505",),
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