import os
import re
from datetime import datetime, time, timedelta
from secrets import token_urlsafe
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, Depends, Request, Response, HTTPException
from backend.dependencies.dependency import get_db
from backend.models.models import User
from backend.schemas.schemas import DemoTask, Completion
from backend import service as svc

task_router = APIRouter(prefix="/api")
COOKIE = "tasksync"
BOT = os.getenv("BOT_USERNAME", "")


def configured():
    return bool(re.fullmatch(r"[a-zA-Z0-9_]{2,29}[Bb][Oo][Tt]", BOT))


def guest_zone(request: Request):
    name = request.headers.get("X-Time-Zone", "UTC")
    if len(name) <= 64 and re.fullmatch(r"[a-zA-Z0-9_+/-]+", name):
        try:
            return ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            pass
    raise HTTPException(422, "Неизвестный часовой пояс")


def available(request):
    return configured() and (
        os.getenv("TELEGRAM_MODE") == "polling" or request.app.state.webhook is not None
    )


async def current(request: Request, db=Depends(get_db)):
    return await svc.owner(
        db,
        User.session_hash == svc.digest(request.cookies.get(COOKIE, "")),
        request.method != "GET",
    )


@task_router.post("/guest")
async def start(
    request: Request, response: Response, zone=Depends(guest_zone), db=Depends(get_db)
):
    try:
        await current(request, db)
    except HTTPException as error:
        if error.status_code != 401:
            raise
        key = await svc.guest(db, zone)
        await db.commit()
        response.set_cookie(
            COOKIE,
            key,
            max_age=svc.TTL,
            httponly=True,
            samesite="strict",
            secure=os.getenv("COOKIE_SECURE") == "1" or request.url.scheme == "https",
        )
    return {"ok": True}


def fields(data):
    return {
        **data.model_dump(),
        "deadline": (
            datetime.combine(data.deadline, time.min) if data.deadline else None
        ),
    }


@task_router.get("/tasks")
async def show(request: Request, user=Depends(current), db=Depends(get_db)):
    rows = await svc.tasks(db, user)
    return {
        "linked": user.telegram_id is not None,
        "available": available(request),
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description or "",
                "is_completed": t.is_completed,
                "deadline": t.deadline.date() if t.deadline else None,
            }
            for t in rows
        ],
    }


@task_router.post("/tasks", status_code=201)
async def add(data: DemoTask, user=Depends(current), db=Depends(get_db)):
    task = await svc.create(db, user, **fields(data))
    await db.commit()
    return {"id": task.id}


@task_router.put("/tasks/{task_id}")
async def edit(
    task_id: int, data: DemoTask | Completion, user=Depends(current), db=Depends(get_db)
):
    task = await svc.owned_task(db, user, task_id)
    for key, value in (
        fields(data) if isinstance(data, DemoTask) else data.model_dump()
    ).items():
        setattr(task, key, value)
    await db.commit()
    return {"ok": True}


@task_router.delete("/tasks/{task_id}")
async def remove(task_id: int, user=Depends(current), db=Depends(get_db)):
    await db.delete(await svc.owned_task(db, user, task_id))
    await db.commit()
    return {"ok": True}


@task_router.post("/reset")
async def reset(zone=Depends(guest_zone), user=Depends(current), db=Depends(get_db)):
    await svc.seed(db, user, zone)
    user.link_hash = user.link_until = user.telegram_id = None
    await db.commit()
    return {"ok": True}


@task_router.post("/link")
async def link(request: Request, user=Depends(current), db=Depends(get_db)):
    if not available(request) or user.telegram_id:
        raise HTTPException(409, "Подключение недоступно")
    code = token_urlsafe(24)
    user.link_hash = svc.digest(code)
    issued = svc.now()
    user.link_until = min(user.expires, issued + timedelta(minutes=5))
    await db.commit()
    return {
        "url": f"https://t.me/{BOT}?start={code}",
        "expires_in": (user.link_until - issued).total_seconds(),
    }
