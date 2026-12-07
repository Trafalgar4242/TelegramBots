import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    CallbackQuery,
)
from dotenv import load_dotenv

from database import (
    count_users,
    create_table,
    delete_user,
    get_all_users,
    get_user,
    save_user,
    update_user,
)

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
except ValueError:
    ADMIN_ID = 0

logger = logging.getLogger(__name__)

# Обычные пользователи
router = Router()

# Админские команды: хендлеры видят только сообщения от ADMIN_ID.
# Для остальных эти команды просто "неизвестные". Если ADMIN_ID не задан (0),
# не совпадёт никто.
admin_router = Router()
admin_router.message.filter(F.from_user.id == ADMIN_ID)

BTN_ABOUT = "👤 О боте"
BTN_HELP = "❓ Помощь"
BUTTONS = {BTN_ABOUT, BTN_HELP}

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_ABOUT), KeyboardButton(text=BTN_HELP)]],
    resize_keyboard=True,
)
inline_keyboard = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(
                text="👤 Мой профиль",
                callback_data="profile"
            )
        ],
        [
            InlineKeyboardButton(
                text="❓ Помощь",
                callback_data="help"
            )
        ]
    ]
)

# Обычный текст: не команда и не кнопка. Подставляется в хендлеры диалогов.
PLAIN_TEXT = (F.text, ~F.text.startswith("/"), ~F.text.in_(BUTTONS))


class UserInfo(StatesGroup):
    waiting_for_name = State()
    waiting_for_age = State()
    waiting_for_new_name = State()
    waiting_for_new_age = State()


class AdminInfo(StatesGroup):
    waiting_for_user_id = State()
    waiting_for_delete_id = State()


DIALOG_STATES = (
    UserInfo.waiting_for_name,
    UserInfo.waiting_for_age,
    UserInfo.waiting_for_new_name,
    UserInfo.waiting_for_new_age,
    AdminInfo.waiting_for_user_id,
    AdminInfo.waiting_for_delete_id,
)


# ---------- Вспомогательные функции ----------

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


def parse_name(text: str) -> tuple[str | None, str | None]:
    """Возвращает (имя, None) или (None, текст ошибки)."""
    name = text.strip()
    if not name:
        return None, "Имя не может быть пустым, попробуй ещё раз."
    if len(name) > 50:
        return None, "Слишком длинное имя, максимум 50 символов."
    return name, None


def parse_age(text: str) -> tuple[int | None, str | None]:
    """Возвращает (возраст, None) или (None, текст ошибки)."""
    try:
        age = int(text.strip())
    except ValueError:
        return None, "Введи возраст цифрами!"
    if not 1 <= age <= 120:
        return None, "Введи возраст от 1 до 120!"
    return age, None


def parse_user_id(text: str) -> int | None:
    try:
        return int(text.strip())
    except ValueError:
        return None


def split_text(lines: list[str], limit: int = 4000) -> list[str]:
    """Режет длинный текст на части: у Telegram лимит 4096 символов."""
    chunks, current = [], ""
    for line in lines:
        if current and len(current) + len(line) + 1 > limit:
            chunks.append(current)
            current = ""
        current += line + "\n"
    if current:
        chunks.append(current)
    return chunks


USER_COMMANDS = [
    BotCommand(command="start", description="Запустить бота"),
    BotCommand(command="help", description="Помощь"),
    BotCommand(command="name", description="Заполнить профиль"),
    BotCommand(command="profile", description="Мой профиль"),
    BotCommand(command="edit_name", description="Изменить имя"),
    BotCommand(command="edit_age", description="Изменить возраст"),
    BotCommand(command="cancel", description="Отменить диалог"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="users", description="Количество пользователей"),
    BotCommand(command="users_list", description="Список пользователей"),
    BotCommand(command="user_info", description="Информация о пользователе"),
    BotCommand(command="delete_user", description="Удалить пользователя"),
]

HELP_TEXT = (
    "Доступные команды:\n"
    "/start — запустить бота\n"
    "/help — помощь\n"
    "/name — заполнить профиль\n"
    "/profile — мой профиль\n"
    "/edit_name — изменить имя\n"
    "/edit_age — изменить возраст\n"
    "/cancel — отменить диалог"
)

ADMIN_HELP_TEXT = (
    "\n\nКоманды администратора:\n"
    "/users — количество пользователей\n"
    "/users_list — список пользователей\n"
    "/user_info — информация по ID\n"
    "/delete_user — удалить пользователя по ID"
)


# ======================================================================
#                     АДМИНСКИЙ РОУТЕР
# ======================================================================

@admin_router.message(Command("users"))
async def users_command(message: Message):
    await message.answer(
        f"👥 Всего зарегистрировано пользователей: {count_users()}"
    )


@admin_router.message(Command("users_list"))
async def users_list_command(message: Message):
    users = get_all_users()

    if not users:
        await message.answer("Пока нет зарегистрированных пользователей.")
        return

    lines = ["📋 Список пользователей:\n"]
    for user_id, name, age in users:
        lines.append(f"👤 {name}, {age} {years_word(age)} (ID {user_id})")

    for chunk in split_text(lines):
        await message.answer(chunk)


@admin_router.message(Command("user_info"))
async def user_info_command(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AdminInfo.waiting_for_user_id)
    await message.answer("Введи Telegram ID пользователя (или /cancel):")


@admin_router.message(Command("delete_user"))
async def delete_user_command(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(AdminInfo.waiting_for_delete_id)
    await message.answer(
        "Введи Telegram ID пользователя, которого нужно удалить (или /cancel):"
    )


@admin_router.message(AdminInfo.waiting_for_user_id, *PLAIN_TEXT)
async def process_user_id(message: Message, state: FSMContext):
    target_id = parse_user_id(message.text)
    if target_id is None:
        await message.answer("❌ ID должен состоять из цифр. Попробуй ещё раз или /cancel")
        return

    await state.clear()
    user = get_user(target_id)

    if user is None:
        await message.answer("❌ Пользователь не найден.")
        return

    _, name, age = user
    await message.answer(
        "👤 Информация о пользователе:\n\n"
        f"🆔 ID: {target_id}\n"
        f"📛 Имя: {name}\n"
        f"🎂 Возраст: {age} {years_word(age)}"
    )


@admin_router.message(AdminInfo.waiting_for_delete_id, *PLAIN_TEXT)
async def process_delete_id(message: Message, state: FSMContext):
    target_id = parse_user_id(message.text)
    if target_id is None:
        await message.answer("❌ ID должен состоять из цифр. Попробуй ещё раз или /cancel")
        return

    await state.clear()

    if delete_user(target_id):
        await message.answer(f"✅ Пользователь {target_id} удалён.")
    else:
        await message.answer("❌ Пользователь не найден.")


# ======================================================================
#                     ОБЫЧНЫЙ РОУТЕР
# ======================================================================

# ---------- Команды (работают в любом состоянии) ----------

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! Я твой первый Telegram-бот! 🚀",
        reply_markup=inline_keyboard,
    )


@router.message(Command("help"))
async def help_command(message: Message):
    text = HELP_TEXT
    if message.from_user.id == ADMIN_ID:
        text += ADMIN_HELP_TEXT
    await message.answer(text)


@router.callback_query(F.data == "help")
async def help_callback(callback: CallbackQuery):
    await callback.message.answer(HELP_TEXT)
    await callback.answer()


@router.message(Command("profile"))
async def profile(message: Message):
    user = get_user(message.from_user.id)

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


@router.callback_query(F.data == "profile")
async def profile_callback(callback: CallbackQuery):
    user = get_user(callback.from_user.id)

    if user is None:
        await callback.message.answer(
            "У тебя пока нет профиля. Напиши /name"
        )
    else:
        _, name, age = user
        await callback.message.answer(
            f"👤 Твой профиль\n\n"
            f"Имя: {name}\n"
            f"Возраст: {age} {years_word(age)}"
        )

    await callback.answer()


@router.message(Command("name"))
async def ask_name(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(UserInfo.waiting_for_name)
    await message.answer("Как тебя зовут?")


@router.message(Command("edit_name"))
async def edit_name(message: Message, state: FSMContext):
    await state.clear()

    if get_user(message.from_user.id) is None:
        await message.answer("Сначала создай профиль командой /name")
        return

    await state.set_state(UserInfo.waiting_for_new_name)
    await message.answer("Введи новое имя:")


@router.message(Command("edit_age"))
async def edit_age(message: Message, state: FSMContext):
    await state.clear()

    if get_user(message.from_user.id) is None:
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
    await message.answer("Диалог отменён.")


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


# ---------- Диалоги: имя и возраст ----------
# Команды и кнопки отсекаются фильтром PLAIN_TEXT и обрабатываются выше.

@router.message(UserInfo.waiting_for_name, *PLAIN_TEXT)
async def get_name(message: Message, state: FSMContext):
    name, error = parse_name(message.text)
    if error:
        await message.answer(error)
        return

    await state.update_data(name=name)
    await state.set_state(UserInfo.waiting_for_age)
    await message.answer(f"Приятно познакомиться, {name}!\nСколько тебе лет?")


@router.message(UserInfo.waiting_for_age, *PLAIN_TEXT)
async def get_age(message: Message, state: FSMContext):
    age, error = parse_age(message.text)
    if error:
        await message.answer(error)
        return

    data = await state.get_data()
    name = data["name"]

    save_user(message.from_user.id, name, age)
    await state.clear()

    await message.answer(
        f"{name}, тебе {age} {years_word(age)}! Рад знакомству! 🎉"
    )


@router.message(UserInfo.waiting_for_new_name, *PLAIN_TEXT)
async def get_new_name(message: Message, state: FSMContext):
    new_name, error = parse_name(message.text)
    if error:
        await message.answer(error)
        return

    user = get_user(message.from_user.id)
    if user is None:
        await state.clear()
        await message.answer("Профиль не найден. Напиши /name.")
        return

    _, _, age = user
    update_user(message.from_user.id, new_name, age)

    await state.clear()
    await message.answer(f"Имя успешно изменено на {new_name}! 🎉")


@router.message(UserInfo.waiting_for_new_age, *PLAIN_TEXT)
async def get_new_age(message: Message, state: FSMContext):
    new_age, error = parse_age(message.text)
    if error:
        await message.answer(error)
        return

    user = get_user(message.from_user.id)
    if user is None:
        await state.clear()
        await message.answer("Профиль не найден. Напиши /name.")
        return

    _, name, _ = user
    update_user(message.from_user.id, name, new_age)

    await state.clear()
    await message.answer(
        f"Возраст успешно изменён на {new_age} {years_word(new_age)}! 🎉"
    )


# ---------- Запасные хендлеры внутри диалога ----------

# Неизвестная команда, пока бот ждёт ответ
@router.message(StateFilter(*DIALOG_STATES), F.text.startswith("/"))
async def unknown_command_in_dialog(message: Message):
    await message.answer("Сейчас я жду ответ. Для выхода напиши /cancel.")


# Фото, стикер и т.п., пока бот ждёт ответ
@router.message(StateFilter(*DIALOG_STATES))
async def wrong_content(message: Message):
    await message.answer("Пожалуйста, отправь текстовое сообщение.")


# ---------- Эхо и неизвестные команды: самыми последними ----------

@router.message(F.text, ~F.text.startswith("/"))
async def echo(message: Message):
    await message.answer(f"Ты написал: {message.text}")


@router.message(F.text.startswith("/"))
async def unknown_command(message: Message):
    await message.answer("Неизвестная команда. Напиши /help.")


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
    # Порядок важен: админский роутер проверяется первым
    dp.include_router(admin_router)
    dp.include_router(router)

    # Общее меню команд для всех
    await bot.set_my_commands(USER_COMMANDS)

    # Расширенное меню только для администратора
    if ADMIN_ID:
        try:
            await bot.set_my_commands(
                ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=ADMIN_ID)
            )
        except TelegramAPIError as e:
            logger.warning(
                "Не удалось задать меню админа (он писал боту /start?): %s", e
            )
    else:
        logger.warning("ADMIN_ID не задан: админские команды отключены")

    try:
        logger.info("Бот запущен")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
