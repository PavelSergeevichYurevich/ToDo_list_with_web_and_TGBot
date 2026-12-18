import asyncio
import os
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from backend.database.database import AsyncSessionLocal, engine
from backend.routes import task
from backend.service import cleanup


async def housekeeping():
    while True:
        await asyncio.sleep(900)
        try:
            await cleanup()
        except Exception:
            print("Guest cleanup failed, retrying in 15 minutes")


@asynccontextmanager
async def lifespan(app):
    await cleanup()
    workers = [asyncio.create_task(housekeeping())]
    hook = None
    if os.getenv("TELEGRAM_MODE") == "webhook" and task.configured():
        try:
            from bot.webhook import Webhook

            hook = Webhook(task.BOT)
            workers.append(asyncio.create_task(hook.run()))
        except Exception:
            logging.getLogger(__name__).error(
                "Webhook disabled. Check Telegram settings."
            )
    app.state.webhook = hook
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        for worker in workers:
            with suppress(asyncio.CancelledError):
                await worker
        if hook:
            await hook.client.session.close()
        await engine.dispose()


app = FastAPI(title="TaskSync", lifespan=lifespan, openapi_url=None)
app.include_router(task.task_router)
root = Path(__file__).parent
app.mount("/static", StaticFiles(directory=root / "static"))
templates = Jinja2Templates(directory=root / "templates")


@app.exception_handler(RequestValidationError)
async def invalid_input(request, error):
    return JSONResponse({"detail": "Проверьте название, описание и срок задачи."}, 422)


@app.get("/")
async def home(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.post("/telegram/webhook")
async def telegram(request: Request):
    hook = request.app.state.webhook
    if not hook:
        raise HTTPException(503 if os.getenv("TELEGRAM_MODE") == "webhook" else 404)
    return await hook.receive(request)


@app.get("/live")
async def live():
    # Render's frequent probes must not prevent Neon from suspending.
    return {"ok": True}


@app.get("/health")
async def health():
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))
    return {"ok": True}


# One Uvicorn worker. Bound both the number of keys and total traffic.
counts = {}
window = 0


def limited(ip, guest):
    global window
    minute = int(monotonic() // 60)
    if minute != window:
        counts.clear()
        window = minute
    for key, limit in [("global", 3000), (ip, 150)] + (
        [(("guest", ip), 10), ("guests", 100)] if guest else []
    ):
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > limit:
            return True
    return False


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.url.path.startswith("/static/") and request.url.path not in {
        "/static/logo.svg",
        "/static/css/styles.css",
        "/static/app.js",
    }:
        return JSONResponse({}, 404)
    if request.url.path.startswith("/api/"):
        if limited(request.client.host, request.url.path == "/api/guest"):
            return JSONResponse(
                {"detail": "Слишком много запросов. Подождите минуту."}, 429
            )
        if request.method != "GET":
            # Browsers cannot set this header cross-origin without CORS preflight.
            if (
                request.headers.get("x-tasksync") != "1"
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
            ):
                return JSONResponse({"detail": "Запрос отклонён"}, 403)
            if (
                request.headers.get("content-type", "").split(";")[0]
                != "application/json"
            ):
                return JSONResponse({"detail": "Требуется JSON"}, 415)
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return JSONResponse({"detail": "Запрос слишком большой"}, 413)
            request._body = bytes(body)  # Replay the bounded stream to FastAPI.
    response = await call_next(request)
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        }
    )
    return response
