import asyncio
import logging
import os

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

dp = Dispatcher()


@dp.message(Command("start"))
async def start(message: Message):
  await message.answer("Привет! Я бот. Напиши что-нибудь 🙂")


@dp.message(Command("help"))
async def help_cmd(message: Message):
  await message.answer("Команды: /start, /help\nПросто отправь текст — я повторю.")


@dp.message()
async def echo(message: Message):
  await message.answer(f"Ты написал: {message.text}")


async def main():
  logging.basicConfig(level=logging.INFO)
  bot = Bot(TOKEN)
  await dp.start_polling(bot)


if __name__ == "__main__":
  asyncio.run(main())
