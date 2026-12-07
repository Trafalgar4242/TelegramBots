import asyncio
import logging
import os

from database import (
    create_table,
    save_user,
    get_user,
    update_user,
    count_users,
    get_all_users,
    delete_user,
)
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

logger = logging.getLogger(__name__)
router = Router()

BTN_ABOUT = "👤 О боте"
BTN_HELP = "❓ Помощь"

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_ABOUT), KeyboardButton(text=BTN_HELP)]],
    resize_keyboard=True,
)


class UserInfo(StatesGroup):
    waiting_for_name = State()
    waiting_for_age = State()
    waiting_for_new_name = State()
    waiting_for_new_age = State()
    waiting_for_user_id = State()
    waiting_for_delete_id = State()


def years_word(n: int) -> str:
    """Правильное склонение: 1 год, 2 года, 5 лет, 21 год."""
    if 11 <= n % 100 <= 14:
        return "лет"
    last = n % 10
    if last == 1:
        return "год"
    if 2 <= last <= 4:
        return "года"
    return "лет"


# ---------- Команды (работают в любом состоянии) ----------

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! Я твой первый Telegram-бот! 🚀",
        reply_markup=main_keyboard,
    )


@router.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "Доступные команды:\n"
        "/start — запустить бота\n"
        "/help — помощь\n"
        "/name — заполнить профиль\n"
        "/edit_name — изменить имя\n"
        "/edit_age — изменить возраст\n"
        "/profile — мой профиль\n"
        "/cancel — отменить диалог\n"
        "/users — количество пользователей"

    )


@router.message(Command("profile"))
async def profile(message: Message):
    user_id = message.from_user.id

    user = get_user(user_id)

    if user is None:
        await message.answer(
            "У тебя пока нет профиля. Напиши /name, чтобы зарегистрироваться."
        )
        return

    _, name, age = user

    await message.answer(
        "👤 Твой профиль\n\n"
        f"Имя: {name}\n"
        f"Возраст: {age} {years_word(age)}"
    )

@router.message(Command("users"))
async def users_command(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ У тебя нет доступа к этой команде.")
        return

    total = count_users()

    await message.answer(
        f"👥 Всего зарегистрировано пользователей: {total}"
    )

@router.message(Command("users_list"))
async def users_list_command(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ У тебя нет доступа к этой команде.")
        return

    users = get_all_users()

    if not users:
        await message.answer("Пока нет зарегистрированных пользователей.")
        return

    text = "📋 Список пользователей:\n\n"

    for user in users:
        user_id, name, age = user
        text += f"👤 {name}, {age} лет\n"

    await message.answer(text)

@router.message(Command("user_info"))
async def user_info_command(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ У тебя нет доступа к этой команде.")
        return

    await state.set_state(UserInfo.waiting_for_user_id)
    await message.answer("Введи Telegram ID пользователя:")

@router.message(Command("delete_user"))
async def delete_user_command(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ У тебя нет доступа к этой команде.")
        return

    await state.set_state(UserInfo.waiting_for_delete_id)
    await message.answer("Введи Telegram ID пользователя, которого нужно удалить:")

@router.message(UserInfo.waiting_for_user_id, F.text)
async def process_user_id(message: Message, state: FSMContext):
    if not message.text.isdigit():
        await message.answer("❌ ID должен содержать только цифры. Попробуй ещё раз:")
        return

    user_id = int(message.text)

    user = get_user(user_id)

    if user is None:
        await message.answer("❌ Пользователь не найден.")
        await state.clear()
        return

    user_id, name, age = user

    await message.answer(
        f"👤 Информация о пользователе:\n\n"
        f"🆔 ID: {user_id}\n"
        f"📛 Имя: {name}\n"
        f"🎂 Возраст: {age}"
    )

    await state.clear()

@router.message(Command("name"))
async def ask_name(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(UserInfo.waiting_for_name)
    await message.answer("Как тебя зовут?")

@router.message(Command("edit_name"))
async def edit_name(message: Message, state: FSMContext):
    await state.clear()

    user = get_user(message.from_user.id)

    if user is None:
        await message.answer("Сначала создай профиль командой /name")
        return

    await state.set_state(UserInfo.waiting_for_new_name)
    await message.answer("Введи новое имя:")

@router.message(Command("edit_age"))
async def edit_age(message: Message, state: FSMContext):
    await state.clear()

    user = get_user(message.from_user.id)

    if user is None:
        await message.answer("Сначала создай профиль командой /name")
        return

    await state.set_state(UserInfo.waiting_for_new_age)
    await message.answer("Введи новый возраст:")


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    if await state.get_state() is None:
        await message.answer("Нечего отменять 🙂")
        return
    await state.clear()
    await message.answer("Диалог отменён. Чтобы начать заново, напиши /name")


# ---------- Кнопки (прерывают диалог) ----------

@router.message(F.text == BTN_ABOUT)
async def about(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Я demo_bot! 🤖\n"
        "Я создан на Python с помощью aiogram."
    )


@router.message(F.text == BTN_HELP)
async def help_button(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Нажми кнопку «О боте», чтобы узнать обо мне.")


# ---------- Диалог: имя и возраст ----------
# Кнопки и команды уже обработаны выше, поэтому сюда они не дойдут.

@router.message(
    UserInfo.waiting_for_name,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({BTN_ABOUT, BTN_HELP})
)
async def get_name(message: Message, state: FSMContext):
    name = message.text.strip()

    if not name:
        await message.answer("Имя не может быть пустым, попробуй ещё раз.")
        return
    if len(name) > 50:
        await message.answer("Слишком длинное имя, максимум 50 символов.")
        return

    await state.update_data(name=name)
    await state.set_state(UserInfo.waiting_for_age)
    await message.answer(f"Приятно познакомиться, {name}!\nСколько тебе лет?")

@router.message(
    UserInfo.waiting_for_new_name,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({BTN_ABOUT, BTN_HELP})
)
async def get_new_name(message: Message, state: FSMContext):
    new_name = message.text.strip()

    if not new_name:
        await message.answer("Имя не может быть пустым!")
        return

    if len(new_name) > 50:
        await message.answer("Слишком длинное имя, максимум 50 символов.")
        return

    user_id = message.from_user.id
    user = get_user(user_id)

    if user is None:
        await state.clear()
        await message.answer("Профиль не найден. Напиши /name.")
        return

    _, _, age = user
    update_user(user_id, new_name, age)

    await state.clear()
    await message.answer(f"Имя успешно изменено на {new_name}! 🎉")

@router.message(
    UserInfo.waiting_for_new_age,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({BTN_ABOUT, BTN_HELP})
)
async def get_new_age(message: Message, state: FSMContext):
    try:
        new_age = int(message.text.strip())
    except ValueError:
        await message.answer("Введи возраст цифрами!")
        return

    if not 1 <= new_age <= 120:
        await message.answer("Введи возраст от 1 до 120!")
        return

    user_id = message.from_user.id
    user = get_user(user_id)

    if user is None:
        await state.clear()
        await message.answer("Профиль не найден. Напиши /name.")
        return

    _, name, _ = user
    update_user(user_id, name, new_age)

    await state.clear()
    await message.answer(
        f"Возраст успешно изменён на {new_age} {years_word(new_age)}! 🎉"
    )
   
@router.message(
    UserInfo.waiting_for_age,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({BTN_ABOUT, BTN_HELP})
)
async def get_age(message: Message, state: FSMContext):
    try:
        age = int(message.text.strip())
    except ValueError:
        await message.answer("Введи возраст цифрами!")
        return

    if not 1 <= age <= 120:
        await message.answer("Введи возраст от 1 до 120!")
        return

    data = await state.get_data()

    user_id = message.from_user.id
    name = data["name"]

    save_user(user_id, name, age)

    await state.clear()

    await message.answer(
        f"{name}, тебе {age} {years_word(age)}! Рад знакомству! 🎉"
    )

# Если в состоянии пришло не текстовое сообщение (фото, стикер и т.д.)
@router.message(UserInfo.waiting_for_name)
@router.message(UserInfo.waiting_for_age)
@router.message(UserInfo.waiting_for_new_name)
@router.message(UserInfo.waiting_for_new_age)
async def wrong_content(message: Message):
    await message.answer("Пожалуйста, отправь текстовое сообщение.")


# ---------- Эхо: последним ----------

@router.message(F.text, ~F.text.startswith("/"))
async def echo(message: Message):
    await message.answer(f"Ты написал: {message.text}")


# ---------- Запуск ----------

async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not TOKEN:
        raise ValueError("Не найден BOT_TOKEN в файле .env")

    create_table()

    bot = Bot(token=TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    # Меню команд рядом с полем ввода
    await bot.set_my_commands([
        BotCommand(command="start", description="Запустить бота"),
        BotCommand(command="help", description="Помощь"),
        BotCommand(command="name", description="Заполнить профиль"),
        BotCommand(command="cancel", description="Отменить диалог"),
        BotCommand(command="profile", description="Мой профиль"),
        BotCommand(command="edit_name", description="Изменить имя"),
        BotCommand(command="edit_age", description="Изменить возраст"),
        BotCommand(command="users", description="Количество пользователей"),
    ])

    try:
        logger.info("Бот запущен")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())