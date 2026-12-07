import asyncio
import html
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

import config

load_dotenv()
logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

TZ = ZoneInfo(config.TIMEZONE)
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
ACTIVE = ("pending", "confirmed")

router = Router()

# ---------------------------------------------------------------- БАЗА ДАННЫХ
db = sqlite3.connect("bot.db")
db.row_factory = sqlite3.Row
db.executescript(
    """
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER, username TEXT, name TEXT, phone TEXT,
    service TEXT, price INTEGER, start TEXT, minutes INTEGER,
    status TEXT DEFAULT 'pending', reminded INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS days_off (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ai_usage (user_id INTEGER, day TEXT, cnt INTEGER, PRIMARY KEY (user_id, day));
"""
)


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


def parse_dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def free_slots(day: date, minutes: int) -> list[str]:
    if day.weekday() in config.DAYS_OFF_WEEKDAYS:
        return []
    if db.execute("SELECT 1 FROM days_off WHERE day=?", (day.isoformat(),)).fetchone():
        return []
    rows = db.execute(
        "SELECT start, minutes FROM bookings WHERE start LIKE ? AND status IN ('pending','confirmed')",
        (day.isoformat() + "%",),
    ).fetchall()
    busy = []
    for r in rows:
        st = parse_dt(r["start"])
        s = st.hour * 60 + st.minute
        busy.append((s, s + r["minutes"] + config.BUFFER_MIN))

    result = []
    t = hm(config.WORK_START)
    end = hm(config.WORK_END)
    earliest = now() + timedelta(hours=config.MIN_NOTICE_HOURS)
    while t + minutes <= end:
        slot_dt = datetime(day.year, day.month, day.day, t // 60, t % 60)
        overlap = any(t < b_end and t + minutes + config.BUFFER_MIN > b_start for b_start, b_end in busy)
        if not overlap and slot_dt > earliest:
            result.append(f"{t // 60:02d}:{t % 60:02d}")
        t += config.SLOT_STEP_MIN
    return result


def fmt_dt(s: str) -> str:
    d = parse_dt(s)
    return f"{d:%d.%m.%Y} ({WEEKDAYS[d.weekday()]}) в {d:%H:%M}"


# ---------------------------------------------------------------------- МЕНЮ
BTN_SERVICES = "💅 Услуги и цены"
BTN_BOOK = "📅 Записаться"
BTN_MY = "📋 Мои записи"
BTN_CONTACTS = "📍 Контакты"
BTN_ASK = "❓ Задать вопрос"


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_BOOK), KeyboardButton(text=BTN_SERVICES)],
            [KeyboardButton(text=BTN_MY), KeyboardButton(text=BTN_CONTACTS)],
            [KeyboardButton(text=BTN_ASK)],
        ],
        resize_keyboard=True,
    )


class Booking(StatesGroup):
    phone = State()


@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(
        f"Привет, {html.escape(m.from_user.first_name or '')}! 👋\n"
        f"Это бот студии <b>{html.escape(config.SALON_NAME)}</b>, мастер {html.escape(config.MASTER_NAME)}.\n\n"
        "Здесь можно записаться на маникюр, посмотреть цены и задать вопрос.",
        parse_mode="HTML",
        reply_markup=main_menu(),
    )


@router.message(F.text == BTN_SERVICES)
async def services(m: Message, state: FSMContext):
    await state.clear()
    lines = [
        f"• {html.escape(s['name'])} — <b>{s['price']} {config.CURRENCY}</b> (~{s['minutes']} мин)"
        for s in config.SERVICES
    ]
    kb = InlineKeyboardBuilder()
    kb.button(text="📸 Примеры работ", url=config.CHANNEL_URL)
    await m.answer("<b>Услуги и цены</b>\n\n" + "\n".join(lines), parse_mode="HTML", reply_markup=kb.as_markup())


@router.message(F.text == BTN_CONTACTS)
async def contacts(m: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardBuilder()
    kb.button(text="📸 Наш канал", url=config.CHANNEL_URL)
    await m.answer(
        f"📍 {html.escape(config.ADDRESS)}\n"
        f"📞 {html.escape(config.PHONE)}\n"
        f"🕒 {config.WORK_START}–{config.WORK_END}",
        reply_markup=kb.as_markup(),
    )


@router.message(F.text == BTN_ASK)
async def ask_hint(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Напишите ваш вопрос одним сообщением, я отвечу или передам мастеру. 🙂")


# ------------------------------------------------------------------- ЗАПИСЬ
@router.message(F.text == BTN_BOOK)
async def book_start(m: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardBuilder()
    for i, s in enumerate(config.SERVICES):
        kb.button(text=f"{s['name']} — {s['price']} {config.CURRENCY}", callback_data=f"svc:{i}")
    kb.adjust(1)
    await m.answer("Выберите услугу:", reply_markup=kb.as_markup())


@router.callback_query(F.data.startswith("svc:"))
async def pick_service(c: CallbackQuery, state: FSMContext):
    idx = int(c.data.split(":")[1])
    svc = config.SERVICES[idx]
    await state.update_data(svc=idx)
    kb = InlineKeyboardBuilder()
    today = now().date()
    for i in range(config.BOOK_DAYS_AHEAD + 1):
        d = today + timedelta(days=i)
        if free_slots(d, svc["minutes"]):
            kb.button(text=f"{WEEKDAYS[d.weekday()]} {d:%d.%m}", callback_data=f"day:{d.isoformat()}")
    kb.adjust(3)
    if not kb.export():
        await c.message.edit_text("К сожалению, свободных окошек пока нет. Напишите мастеру в «Контакты».")
    else:
        await c.message.edit_text(f"<b>{html.escape(svc['name'])}</b>\nВыберите день:", parse_mode="HTML", reply_markup=kb.as_markup())
    await c.answer()


@router.callback_query(F.data.startswith("day:"))
async def pick_day(c: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if "svc" not in data:
        await c.answer("Начните заново: «Записаться»", show_alert=True)
        return
    day = date.fromisoformat(c.data.split(":", 1)[1])
    svc = config.SERVICES[data["svc"]]
    slots = free_slots(day, svc["minutes"])
    if not slots:
        await c.answer("Это время уже занято, выберите другой день", show_alert=True)
        return
    await state.update_data(day=day.isoformat())
    kb = InlineKeyboardBuilder()
    for t in slots:
        kb.button(text=t, callback_data=f"time:{t}")
    kb.adjust(4)
    await c.message.edit_text(f"{day:%d.%m} ({WEEKDAYS[day.weekday()]})\nВыберите время:", reply_markup=kb.as_markup())
    await c.answer()


@router.callback_query(F.data.startswith("time:"))
async def pick_time(c: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if "day" not in data:
        await c.answer("Начните заново: «Записаться»", show_alert=True)
        return
    t = c.data.split(":", 1)[1]
    await state.update_data(time=t)
    await state.set_state(Booking.phone)
    await c.message.edit_text(f"Время: {t}")
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить мой номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await c.message.answer("Оставьте номер телефона: нажмите кнопку или напишите его сообщением.", reply_markup=kb)
    await c.answer()


@router.message(StateFilter(Booking.phone))
async def got_phone(m: Message, state: FSMContext):
    phone = m.contact.phone_number if m.contact else (m.text or "").strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 10:
        await m.answer("Не похоже на номер телефона. Попробуйте ещё раз, например: +7 900 000-00-00")
        return
    await state.update_data(phone=phone)
    data = await state.get_data()
    svc = config.SERVICES[data["svc"]]
    d = datetime.strptime(f"{data['day']} {data['time']}", "%Y-%m-%d %H:%M")
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить", callback_data="book_ok")
    kb.button(text="✖️ Отмена", callback_data="book_cancel")
    await m.answer("Проверьте запись:", reply_markup=ReplyKeyboardRemove())
    await m.answer(
        f"💅 {html.escape(svc['name'])}\n"
        f"🗓 {d:%d.%m.%Y} ({WEEKDAYS[d.weekday()]}) в {d:%H:%M}\n"
        f"💰 {svc['price']} {config.CURRENCY}\n"
        f"📱 {html.escape(phone)}",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data == "book_cancel")
async def book_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.edit_text("Запись отменена.")
    await c.message.answer("Главное меню:", reply_markup=main_menu())
    await c.answer()


@router.callback_query(F.data == "book_ok")
async def book_ok(c: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    if not {"svc", "day", "time", "phone"} <= data.keys():
        await c.answer("Начните заново: «Записаться»", show_alert=True)
        return
    svc = config.SERVICES[data["svc"]]
    if data["time"] not in free_slots(date.fromisoformat(data["day"]), svc["minutes"]):
        await state.clear()
        await c.message.edit_text("Увы, это время только что заняли. Выберите другое через «Записаться».")
        await c.answer()
        return
    start_s = f"{data['day']} {data['time']}"
    cur = db.execute(
        "INSERT INTO bookings (user_id, username, name, phone, service, price, start, minutes) VALUES (?,?,?,?,?,?,?,?)",
        (c.from_user.id, c.from_user.username, c.from_user.full_name, data["phone"], svc["name"], svc["price"], start_s, svc["minutes"]),
    )
    db.commit()
    bid = cur.lastrowid
    await state.clear()
    await c.message.edit_text(
        f"Готово! Заявка №{bid} отправлена мастеру. Как только она подтвердит запись, я сообщу. 💖"
    )
    await c.message.answer("Главное меню:", reply_markup=main_menu())

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить", callback_data=f"adm_ok:{bid}")
    kb.button(text="✖️ Отклонить", callback_data=f"adm_no:{bid}")
    uname = f"@{c.from_user.username}" if c.from_user.username else f'<a href="tg://user?id={c.from_user.id}">профиль</a>'
    await bot.send_message(
        ADMIN_ID,
        f"🆕 <b>Новая запись №{bid}</b>\n"
        f"👤 {html.escape(c.from_user.full_name)} ({uname})\n"
        f"📱 {html.escape(data['phone'])}\n"
        f"💅 {html.escape(svc['name'])}\n"
        f"🗓 {fmt_dt(start_s)}",
        parse_mode="HTML",
        reply_markup=kb.as_markup(),
    )
    await c.answer()


# ---------------------------------------------------- МОИ ЗАПИСИ / ОТМЕНА
@router.message(F.text == BTN_MY)
async def my_bookings(m: Message, state: FSMContext):
    await state.clear()
    rows = db.execute(
        "SELECT * FROM bookings WHERE user_id=? AND status IN ('pending','confirmed') AND start>=? ORDER BY start",
        (m.from_user.id, now().strftime("%Y-%m-%d %H:%M")),
    ).fetchall()
    if not rows:
        await m.answer("У вас нет предстоящих записей.")
        return
    for r in rows:
        status = "✅ подтверждена" if r["status"] == "confirmed" else "⏳ ждёт подтверждения"
        kb = InlineKeyboardBuilder()
        kb.button(text="Отменить запись", callback_data=f"cancel:{r['id']}")
        await m.answer(
            f"💅 {html.escape(r['service'])}\n🗓 {fmt_dt(r['start'])}\n{status}",
            reply_markup=kb.as_markup(),
        )


@router.callback_query(F.data.startswith("cancel:"))
async def cancel_booking(c: CallbackQuery, bot: Bot):
    bid = int(c.data.split(":")[1])
    r = db.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (bid, c.from_user.id)).fetchone()
    if not r or r["status"] not in ACTIVE:
        await c.answer("Запись уже неактивна", show_alert=True)
        return
    db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
    db.commit()
    await c.message.edit_text("Запись отменена.")
    await bot.send_message(ADMIN_ID, f"❌ Клиент отменил запись №{bid}: {html.escape(r['name'])}, {fmt_dt(r['start'])}", parse_mode="HTML")
    await c.answer()


# -------------------------------------------------------- КНОПКИ МАСТЕРА
@router.callback_query(F.data.startswith("adm_"))
async def admin_decision(c: CallbackQuery, bot: Bot):
    if c.from_user.id != ADMIN_ID:
        await c.answer("Нет доступа", show_alert=True)
        return
    action, bid = c.data.split(":")
    bid = int(bid)
    r = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if not r:
        await c.answer("Запись не найдена", show_alert=True)
        return
    if action == "adm_ok":
        db.execute("UPDATE bookings SET status='confirmed' WHERE id=?", (bid,))
        text, mark = f"✅ Ваша запись подтверждена!\n💅 {html.escape(r['service'])}\n🗓 {fmt_dt(r['start'])}\n📍 {html.escape(config.ADDRESS)}", "✅ Подтверждено"
    else:
        db.execute("UPDATE bookings SET status='rejected' WHERE id=?", (bid,))
        text, mark = "К сожалению, мастер не смог принять запись на это время. Выберите другое через «Записаться» 🙏", "✖️ Отклонено"
    db.commit()
    await c.message.edit_text(c.message.html_text + f"\n\n<b>{mark}</b>", parse_mode="HTML")
    try:
        await bot.send_message(r["user_id"], text, parse_mode="HTML")
    except Exception:
        pass
    await c.answer()


def is_admin(m: Message) -> bool:
    return m.from_user.id == ADMIN_ID


def render_list(rows) -> str:
    if not rows:
        return "Записей нет."
    out = []
    for r in rows:
        icon = "✅" if r["status"] == "confirmed" else "⏳"
        out.append(f"{icon} №{r['id']} {fmt_dt(r['start'])}\n   {html.escape(r['name'])}, {html.escape(r['phone'])}\n   {html.escape(r['service'])}")
    return "\n\n".join(out)


@router.message(Command("today"))
async def cmd_today(m: Message):
    if not is_admin(m):
        return
    rows = db.execute(
        "SELECT * FROM bookings WHERE start LIKE ? AND status IN ('pending','confirmed') ORDER BY start",
        (now().date().isoformat() + "%",),
    ).fetchall()
    await m.answer("<b>Сегодня:</b>\n\n" + render_list(rows), parse_mode="HTML")


@router.message(Command("upcoming"))
async def cmd_upcoming(m: Message):
    if not is_admin(m):
        return
    rows = db.execute(
        "SELECT * FROM bookings WHERE start>=? AND status IN ('pending','confirmed') ORDER BY start LIMIT 30",
        (now().strftime("%Y-%m-%d %H:%M"),),
    ).fetchall()
    await m.answer("<b>Ближайшие записи:</b>\n\n" + render_list(rows), parse_mode="HTML")


@router.message(Command("dayoff", "dayon"))
async def cmd_dayoff(m: Message, command):
    if not is_admin(m):
        return
    arg = (command.args or "").strip()
    try:
        d = datetime.strptime(arg, "%Y-%m-%d").date()
    except ValueError:
        await m.answer("Формат: /dayoff 2026-12-31 (закрыть день) или /dayon 2026-12-31 (открыть)")
        return
    if command.command == "dayoff":
        db.execute("INSERT OR IGNORE INTO days_off VALUES (?)", (d.isoformat(),))
        await m.answer(f"День {d:%d.%m.%Y} закрыт для записи.")
    else:
        db.execute("DELETE FROM days_off WHERE day=?", (d.isoformat(),))
        await m.answer(f"День {d:%d.%m.%Y} снова открыт.")
    db.commit()


# ------------------------------------------------------------------------ ИИ
def system_prompt() -> str:
    services = "\n".join(f"- {s['name']}: {s['price']} {config.CURRENCY}, около {s['minutes']} минут" for s in config.SERVICES)
    return (
        f"Ты вежливый помощник мастера маникюра ({config.MASTER_NAME}, студия «{config.SALON_NAME}»). "
        "Отвечай по-русски, коротко (1-4 предложения), дружелюбно, можно с одним эмодзи.\n"
        "Отвечай ТОЛЬКО на основе информации ниже. Ничего не придумывай. "
        "Если ответа в информации нет, ответь ровно одним словом: НЕ_ЗНАЮ.\n"
        "Если человек хочет записаться, скажи нажать кнопку «📅 Записаться» в меню.\n\n"
        f"Адрес: {config.ADDRESS}\nТелефон: {config.PHONE}\n"
        f"Часы работы: {config.WORK_START}–{config.WORK_END}\n\nУслуги:\n{services}\n\nПравила и FAQ:\n{config.RULES}"
    )


async def ask_gemini(question: str) -> str | None:
    if not GEMINI_API_KEY:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": system_prompt()}]},
        "contents": [{"role": "user", "parts": [{"text": question[:1000]}]}],
        "generationConfig": {"maxOutputTokens": 400, "temperature": 0.3},
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as s:
            async with s.post(url, json=body, headers={"x-goog-api-key": GEMINI_API_KEY}) as resp:
                if resp.status != 200:
                    logging.warning("Gemini HTTP %s: %s", resp.status, await resp.text())
                    return None
                data = await resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        logging.exception("Gemini error")
        return None


def ai_allowed(user_id: int) -> bool:
    today = now().date().isoformat()
    row = db.execute("SELECT cnt FROM ai_usage WHERE user_id=? AND day=?", (user_id, today)).fetchone()
    if row and row["cnt"] >= config.AI_DAILY_LIMIT:
        return False
    db.execute(
        "INSERT INTO ai_usage VALUES (?,?,1) ON CONFLICT(user_id, day) DO UPDATE SET cnt=cnt+1",
        (user_id, today),
    )
    db.commit()
    return True


@router.message(StateFilter(None), F.text)
async def free_text(m: Message, bot: Bot):
    if m.text.startswith("/"):
        return
    if not ai_allowed(m.from_user.id):
        await m.answer("На сегодня лимит вопросов исчерпан. Напишите мастеру напрямую: " + config.PHONE)
        return
    await bot.send_chat_action(m.chat.id, "typing")
    answer = await ask_gemini(m.text)
    if answer and "НЕ_ЗНАЮ" not in answer:
        await m.answer(answer)
        return
    # ИИ не ответил или не знает: передаём мастеру
    uname = f"@{m.from_user.username}" if m.from_user.username else f'<a href="tg://user?id={m.from_user.id}">профиль</a>'
    await bot.send_message(
        ADMIN_ID,
        f"❓ Вопрос от {html.escape(m.from_user.full_name)} ({uname}):\n\n{html.escape(m.text)}",
        parse_mode="HTML",
    )
    await m.answer("Передал ваш вопрос мастеру, она скоро ответит. 💬")


# ------------------------------------------------------------- НАПОМИНАНИЯ
async def reminder_loop(bot: Bot):
    while True:
        try:
            n = now()
            rows = db.execute(
                "SELECT * FROM bookings WHERE status='confirmed' AND reminded=0 AND start>? AND start<=?",
                (n.strftime("%Y-%m-%d %H:%M"), (n + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")),
            ).fetchall()
            for r in rows:
                try:
                    await bot.send_message(
                        r["user_id"],
                        f"⏰ Напоминаю: завтра вы записаны на {html.escape(r['service'])}\n🗓 {fmt_dt(r['start'])}\n📍 {html.escape(config.ADDRESS)}\n\nЕсли планы изменились, отмените запись в «📋 Мои записи».",
                        parse_mode="HTML",
                    )
                except Exception:
                    logging.warning("Не удалось отправить напоминание %s", r["id"])
                db.execute("UPDATE bookings SET reminded=1 WHERE id=?", (r["id"],))
            db.commit()
        except Exception:
            logging.exception("reminder_loop")
        await asyncio.sleep(600)


async def main():
    if not BOT_TOKEN or not ADMIN_ID:
        raise SystemExit("Заполните BOT_TOKEN и ADMIN_ID в файле .env")
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    asyncio.create_task(reminder_loop(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())