import asyncio
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
  Message,
  CallbackQuery,
  InlineKeyboardMarkup,
  InlineKeyboardButton,
)

# -----------------------------
# Config
# -----------------------------
TZ = ZoneInfo("Asia/Almaty")
DB_PATH = "habits.sqlite3"

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

dp = Dispatcher(storage=MemoryStorage())

# -----------------------------
# DB (SQLite, stdlib)
# -----------------------------
def db_connect() -> sqlite3.Connection:
  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row
  return conn

def init_db() -> None:
  with db_connect() as conn:
    conn.execute("""
    CREATE TABLE IF NOT EXISTS habits (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id INTEGER NOT NULL,
      name TEXT NOT NULL,
      goal_ml INTEGER NOT NULL,
      mode TEXT NOT NULL DEFAULT 'progress'
    );
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS habit_logs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      habit_id INTEGER NOT NULL,
      day TEXT NOT NULL,
      progress_ml INTEGER NOT NULL DEFAULT 0,
      is_done INTEGER NOT NULL DEFAULT 0,
      UNIQUE(habit_id, day),
      FOREIGN KEY(habit_id) REFERENCES habits(id)
    );
    """)
    conn.commit()

def add_habit(user_id: int, name: str, goal_ml: int, mode: str = "progress") -> int:
    with db_connect() as conn:
        cur = conn.execute(
            "INSERT INTO habits (user_id, name, goal_ml, mode) VALUES (?, ?, ?, ?)",
            (user_id, name, goal_ml, mode),
        )
        conn.commit()
        return int(cur.lastrowid)

def get_habits(user_id: int) -> list[sqlite3.Row]:
    with db_connect() as conn:
        cur = conn.execute(
            "SELECT id, name, goal_ml, mode FROM habits WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        )
        return cur.fetchall()

def get_or_create_log(habit_id: int, day: str) -> sqlite3.Row:
    with db_connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO habit_logs (habit_id, day, progress_ml, is_done) VALUES (?, ?, 0, 0)",
            (habit_id, day),
        )
        cur = conn.execute(
            "SELECT id, habit_id, day, progress_ml, is_done FROM habit_logs WHERE habit_id = ? AND day = ?",
            (habit_id, day),
        )
        row = cur.fetchone()
        conn.commit()
        return row

def add_progress(habit_id: int, day: str, delta_ml: int) -> sqlite3.Row:
    with db_connect() as conn:
        # read habit
        habit = conn.execute(
            "SELECT id, goal_ml FROM habits WHERE id = ?",
            (habit_id,),
        ).fetchone()
        if habit is None:
            raise ValueError("Habit not found")

        conn.execute(
            "INSERT OR IGNORE INTO habit_logs (habit_id, day, progress_ml, is_done) VALUES (?, ?, 0, 0)",
            (habit_id, day),
        )

        log = conn.execute(
            "SELECT progress_ml FROM habit_logs WHERE habit_id = ? AND day = ?",
            (habit_id, day),
        ).fetchone()

        new_progress = int(log["progress_ml"]) + int(delta_ml)
        if new_progress < 0:
            new_progress = 0

        goal_ml = int(habit["goal_ml"])
        is_done = 1 if new_progress >= goal_ml else 0
        if new_progress > goal_ml:
            new_progress = goal_ml

        conn.execute(
            "UPDATE habit_logs SET progress_ml = ?, is_done = ? WHERE habit_id = ? AND day = ?",
            (new_progress, is_done, habit_id, day),
        )

        updated = conn.execute(
            """
            SELECT hl.id, hl.habit_id, hl.day, hl.progress_ml, hl.is_done, h.goal_ml
            FROM habit_logs hl
            JOIN habits h ON h.id = hl.habit_id
            WHERE hl.habit_id = ? AND hl.day = ?
            """,
            (habit_id, day),
        ).fetchone()

        conn.commit()
        return updated

# -----------------------------
# Helpers
# -----------------------------
def today_str() -> str:
    return datetime.now(TZ).date().isoformat()

def parse_goal_to_ml(text: str) -> int | None:
    t = text.strip().lower().replace(",", ".")
    ml_match = re.search(r"(\d+(?:\.\d+)?)\s*мл", t)
    if ml_match:
        val = float(ml_match.group(1))
        if val <= 0:
            return None
        return int(round(val))

    num_match = re.search(r"(\d+(?:\.\d+)?)", t)
    if not num_match:
        return None
    liters = float(num_match.group(1))
    if liters <= 0:
        return None
    return int(round(liters * 1000))

def fmt_ml_as_l(progress_ml: int, goal_ml: int) -> str:
    return f"{progress_ml/1000:.2f} / {goal_ml/1000:.2f} л"

def habit_today_text(name: str, progress_ml: int, goal_ml: int, is_done: int) -> str:
    status = "✅ Выполнено" if is_done else "⏳ В процессе"
    return f"**{name}**\nСегодня: {fmt_ml_as_l(progress_ml, goal_ml)}\nСтатус: {status}"

def progress_kb(habit_id: int, is_done: int) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="+250 мл", callback_data=f"p:{habit_id}:250"),
            InlineKeyboardButton(text="+500 мл", callback_data=f"p:{habit_id}:500"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# -----------------------------
# FSM: Add Habit
# -----------------------------
class AddHabit(StatesGroup):
    waiting_name = State()
    waiting_goal = State()

# -----------------------------
# Handlers
# -----------------------------
@dp.message(Command("start"))
async def start(message: Message):
    await message.answer(
        "Привет 👋\n"
        "Я помогу добавлять и отслеживать привычки.\n\n"
        "Команды:\n"
        "/add — добавить привычку\n"
        "/today — отметить сегодня"
    )

@dp.message(Command("add"))
async def add(message: Message, state: FSMContext):
    await state.set_state(AddHabit.waiting_name)
    await message.answer("Что трекаем? (например: Вода)")

@dp.message(AddHabit.waiting_name)
async def add_name(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши названием текстом 🙂")
        return

    name = message.text.strip()
    if len(name) < 2:
        await message.answer("Название слишком короткое. Напиши ещё раз.")
        return

    await state.update_data(name=name)
    await state.set_state(AddHabit.waiting_goal)
    await message.answer("Какая цель? (например: 2 л в день)")

@dp.message(AddHabit.waiting_goal)
async def add_goal(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши цель текстом 🙂 Например: 2 л")
        return

    goal_ml = parse_goal_to_ml(message.text)
    if goal_ml is None:
        await message.answer("Не понял цель. Примеры: `2`, `2 л`, `2.5 л`, `2000 мл`")
        return

    data = await state.get_data()
    name = data["name"]

    habit_id = add_habit(
        user_id=message.from_user.id,
        name=name,
        goal_ml=goal_ml,
        mode="progress",
    )

    await state.clear()
    await message.answer(
        f"Готово ✅ Привычка создана:\n{name} — {goal_ml/1000:.2f} л/день\n\n"
        "Теперь напиши /today и отмечай +250 / +500."
    )

@dp.message(Command("today"))
async def today(message: Message):
    habits = get_habits(message.from_user.id)
    if not habits:
        await message.answer("У тебя пока нет привычек. Добавь через /add.")
        return

    day = today_str()
    await message.answer(f"Сегодня: {day}\nОтмечай прогресс кнопками ниже 👇")

    for h in habits:
        log = get_or_create_log(h["id"], day)
        text = habit_today_text(
            name=h["name"],
            progress_ml=int(log["progress_ml"]),
            goal_ml=int(h["goal_ml"]),
            is_done=int(log["is_done"]),
        )

        await message.answer(text, reply_markup=progress_kb(h["id"], int(log["is_done"])))

@dp.callback_query(F.data.startswith("p:"))
async def progress_click(callback: CallbackQuery):
    # формат: p:{habit_id}:{delta_ml}
    try:
        _, habit_id_str, delta_str = callback.data.split(":")
        habit_id = int(habit_id_str)
        delta = int(delta_str)
    except Exception:
        await callback.answer("Ошибка данных кнопки", show_alert=True)
        return

    day = today_str()
    updated = add_progress(habit_id, day, delta)

    # обновим текст сообщения
    new_text = habit_today_text(
        name="Привычка",  # заменим ниже точным названием
        progress_ml=int(updated["progress_ml"]),
        goal_ml=int(updated["goal_ml"]),
        is_done=int(updated["is_done"]),
    )

    # достанем имя привычки
    with db_connect() as conn:
        habit = conn.execute("SELECT name FROM habits WHERE id = ?", (habit_id,)).fetchone()
    if habit:
        new_text = habit_today_text(
            name=habit["name"],
            progress_ml=int(updated["progress_ml"]),
            goal_ml=int(updated["goal_ml"]),
            is_done=int(updated["is_done"]),
        )

    await callback.answer("Записал ✅")
    await callback.message.edit_text(new_text, reply_markup=progress_kb(habit_id, int(updated["is_done"])))

@dp.message()
async def fallback(message: Message, state: FSMContext):
    # fallback работает только если сейчас нет активного сценария FSM
    if await state.get_state() is None:
        await message.answer("Не понял 🤔 Напиши /add или /today.")

# -----------------------------
# Main
# -----------------------------
async def main():
    logging.basicConfig(level=logging.INFO)
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN not found in .env")

    init_db()
    bot = Bot(TOKEN)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
