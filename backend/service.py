"""Shared operations. Callers hold the guest row lock until commit."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe
from fastapi import HTTPException
from sqlalchemy import select, update, delete, func
from sqlalchemy.exc import IntegrityError
from backend.models.models import User, Task
from backend.database.database import AsyncSessionLocal

MAX_TASKS = 50
TTL = 86400


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest(value):
    return sha256(value.encode()).hexdigest()


async def owner(db, condition, writing=True):
    valid = (condition, User.expires > now())
    if writing:
        # Even SQLite takes a write lock before counting or resetting tasks.
        stmt = update(User).where(*valid).values(expires=User.expires).returning(User)
    else:
        stmt = select(User).where(*valid)
    user = await db.scalar(stmt)
    if not user:
        raise HTTPException(401, "Сессия истекла. Обновите страницу.")
    return user


async def cleanup():
    async with AsyncSessionLocal() as db:
        await db.execute(
            delete(User).where(User.expires <= now(), User.session_hash.is_not(None))
        )
        await db.commit()


async def seed(db, user, zone):
    await db.execute(delete(Task).where(Task.user_id == user.id))
    local_date = now().replace(tzinfo=timezone.utc).astimezone(zone).date()
    today = datetime.combine(local_date, datetime.min.time())
    for title, days, done in reversed(
        [
            ("Подготовить коммерческое предложение", 0, False),
            ("Проверить отчёт по продажам", -1, False),
            ("Согласовать встречу с клиентом", 1, False),
            ("Проверить остатки товаров", 0, True),
            ("Подготовить план на неделю", 3, False),
            ("Обновить презентацию проекта", 4, False),
            ("Отправить протокол встречи", -2, True),
            ("Собрать обратную связь", 5, False),
        ]
    ):
        db.add(
            Task(
                user_id=user.id,
                title=title,
                deadline=today + timedelta(days=days),
                is_completed=done,
            )
        )


async def guest(db, zone):
    key = token_urlsafe(32)
    user = User(
        username="demo_" + token_urlsafe(20),
        hashed_password="!",
        session_hash=digest(key),
        expires=now() + timedelta(seconds=TTL),
    )
    db.add(user)
    await db.flush()
    await seed(db, user, zone)
    return key


async def create(db, user, **fields):
    if (
        await db.scalar(select(func.count(Task.id)).where(Task.user_id == user.id))
        >= MAX_TASKS
    ):
        raise HTTPException(409, "Лимит — 50 задач. Удалите одну из задач.")
    task = Task(user_id=user.id, **fields)
    db.add(task)
    await db.flush()
    return task


async def owned_task(db, user, task_id):
    if not 0 < task_id <= 2147483647:
        raise HTTPException(404, "Задача не найдена")
    task = await db.scalar(
        select(Task).where(Task.id == task_id, Task.user_id == user.id)
    )
    if not task:
        raise HTTPException(404, "Задача не найдена")
    return task


async def tasks(db, user):
    return (
        await db.scalars(
            select(Task)
            .where(Task.user_id == user.id)
            .order_by(Task.created_at.desc(), Task.id.desc())
        )
    ).all()


async def confirm(code, telegram_id, db=None):
    if db is None:
        async with AsyncSessionLocal.begin() as session:
            return await confirm(code, telegram_id, session)
    try:
        # A conflicting Telegram account must not abort the outer receipt.
        async with db.begin_nested():
            result = await db.execute(
                update(User)
                .where(
                    User.link_hash == digest(code),
                    User.link_until > now(),
                    User.expires > now(),
                    User.telegram_id.is_(None),
                )
                .values(telegram_id=telegram_id, link_hash=None, link_until=None)
            )
            return result.rowcount == 1
    except IntegrityError:
        return False
