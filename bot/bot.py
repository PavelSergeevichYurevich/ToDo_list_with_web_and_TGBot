"""Private-chat Aiogram adapter. Polling only on explicit CLI invocation."""

import os
import re
import logging
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import (
    Message,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    CallbackQuery,
)
from fastapi import HTTPException
from pydantic import ValidationError
from backend import service
from backend.schemas.schemas import DemoTask
from backend.models.models import User
from backend.database.database import AsyncSessionLocal

router = Router()
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


def get_main_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data="button_show_" + value)]
            for name, value in [
                ("Все задачи", "all"),
                ("Активные", "active"),
                ("Выполненные", "closed"),
            ]
        ]
    )


HELP = "Создать: /add Название\nЗавершить: /done номер\nВернуть: /open номер\nОбновить: /tasks"


@router.message(CommandStart())
async def process_start_command(message: Message):
    parts = message.text.split()
    if len(parts) == 2 and re.fullmatch(r"[\w-]{32}", parts[1]):
        button = InlineKeyboardButton(
            text="Подтвердить подключение", callback_data="link:" + parts[1]
        )
        await message.answer(
            "Подключить Telegram к гостевой сессии? Подтверждайте только свою ссылку. Задачи будут видны в обоих интерфейсах.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
        )
    else:
        await message.answer(
            "Откройте «Telegram» в TaskSync для привязки.\n" + HELP,
            reply_markup=get_main_keyboard(),
        )


@router.callback_query(F.data.startswith("link:"))
async def connect(callback: CallbackQuery):
    ok = await service.confirm(callback.data[5:], callback.from_user.id)
    await callback.answer()
    await callback.message.edit_text(
        (
            "Подключено.\n" + HELP
            if ok
            else "Ссылка недействительна или аккаунт уже связан."
        ),
        reply_markup=get_main_keyboard(),
    )


async def execute(tid, command, arg=""):
    try:
        async with AsyncSessionLocal() as db:
            user = await service.owner(
                db, User.telegram_id == tid, command in ("add", "done", "open")
            )
            if command == "add":
                data = DemoTask(title=arg)
                task = await service.create(db, user, title=data.title)
                result = f"Создана задача №{task.id}"
            elif command in ("done", "open"):
                if not re.fullmatch("[0-9]{1,9}", arg):
                    return "Укажите номер задачи."
                task = await service.owned_task(db, user, int(arg))
                task.is_completed = command == "done"
                result = "Статус обновлён."
            else:
                rows = await service.tasks(db, user)
                lines = [
                    f"{'✓' if t.is_completed else '○'} {t.id}. {t.title}"
                    + (f" · {t.deadline:%d.%m}" if t.deadline else "")
                    for t in rows
                    if command == "all" or t.is_completed == (command == "closed")
                ]
                return "\n".join(lines) or "Задач нет."
            await db.commit()
            return result
    except HTTPException as e:
        return "Подключите сессию в TaskSync." if e.status_code == 401 else e.detail
    except ValidationError:
        return "Введите название от 1 до 100 символов."


async def reply(message, result):
    for i in range(0, len(result), 2000):
        await message.answer(result[i : i + 2000], reply_markup=get_main_keyboard())


@router.callback_query(F.data.startswith("button_show_"))
async def process_show_tasks(callback: CallbackQuery):
    await callback.answer()
    await reply(
        callback.message,
        await execute(callback.from_user.id, callback.data.split("_")[-1]),
    )


@router.message(Command("add", "done", "open", "tasks"))
async def handle(message: Message):
    command, _, arg = message.text.partition(" ")
    await reply(
        message,
        await execute(
            message.from_user.id,
            command.split("@")[0][1:].replace("tasks", "all"),
            arg.strip(),
        ),
    )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    storage = (
        RedisStorage.from_url(os.environ["REDIS_URL"])
        if os.getenv("REDIS_URL")
        else None
    )
    dp = Dispatcher(storage=storage)
    dp.include_router(router)
    dp.run_polling(Bot(os.environ["TOKEN"]))
