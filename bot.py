
import asyncio
import os

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")

dp = Dispatcher()
class UserInfo(StatesGroup):
    waiting_for_name = State()
    waiting_for_age = State()
main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="👤 О боте"),
            KeyboardButton(text="❓ Помощь")
        ]
    ],
    resize_keyboard=True
)

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я твой первый Telegram-бот! 🚀",
        reply_markup=main_keyboard
    )

@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "Доступные команды:\n"
        "/start — запустить бота\n"
        "/help — помощь\n"
        "/cancel — отменить диалог\n"
        "/name — узнать имя и возраст"
    )

@dp.message(Command("name"))
async def ask_name(message: Message, state: FSMContext):
    await message.answer("Как тебя зовут?")
    await state.set_state(UserInfo.waiting_for_name)

@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Диалог отменён. Чтобы начать заново, напиши /name")

@dp.message(
    UserInfo.waiting_for_name,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({"👤 О боте", "❓ Помощь"})
)
async def get_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text)

    await message.answer(
        f"Приятно познакомиться, {message.text}!\n"
        "Сколько тебе лет?"
    )

    await state.set_state(UserInfo.waiting_for_age)

@dp.message(
    UserInfo.waiting_for_age,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_({"👤 О боте", "❓ Помощь"})
)
async def get_age(message: Message, state: FSMContext):

    if not message.text or not message.text.isdigit():
        await message.answer("Введи возраст цифрами!")
        return

    age = int(message.text)

    if not 1 <= age <= 120:
        await message.answer("Введи возраст от 1 до 120!")
        return

    data = await state.get_data()
    name = data["name"]

    await message.answer(
        f"{name}, тебе {age} лет! Рад знакомству! 🎉"
    )

    await state.clear()

# Кнопка «О боте»
@dp.message(F.text == "👤 О боте")
async def about(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Я demo_bot! 🤖\n"
        "Я создан на Python с помощью aiogram."
    )


# Кнопка «Помощь»
@dp.message(F.text == "❓ Помощь")
async def help(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Нажми кнопку «О боте», чтобы узнать обо мне."
    )
# Ответ на остальные сообщения
@dp.message()
async def echo(message: Message):
    if message.text:
        await message.answer(
            f"Ты написал: {message.text}"
        )

async def main():
    if not TOKEN:
        raise ValueError("Не найден токен в файле .env")

    bot = Bot(token=TOKEN)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
