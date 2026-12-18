import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import AsyncMock
from secrets import token_urlsafe, randbelow

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from backend import main, service
from backend.database.database import AsyncSessionLocal, cloud_url
from backend.models.models import TelegramUpdate
from backend.routes import task
from bot import webhook

PATH = "/telegram/webhook"
SECRET = "X-Telegram-Bot-Api-Secret-Token"
WEB = {"X-TaskSync": "1", "Content-Type": "application/json"}


def message(tid, text, number=1):
    return {
        "update_id": number,
        "message": {
            "message_id": number,
            "date": 1700000000,
            "from": {"id": tid, "first_name": "Demo", "is_bot": False},
            "chat": {"id": tid, "type": "private"},
            "text": text,
        },
    }


async def receipt(bot_id, number):
    async with AsyncSessionLocal() as db:
        return await db.get(TelegramUpdate, (bot_id, number))


def wait_for(predicate):
    for _ in range(150):
        if predicate():
            return
        time.sleep(0.04)
    pytest.fail("Timed out waiting for outbox")


@pytest.fixture
def setup_hook(monkeypatch):
    secret = token_urlsafe(32)
    bot_id = 100000 + randbelow(800000)
    monkeypatch.setenv("TELEGRAM_MODE", "webhook")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setenv("WEBHOOK_SECRET", secret)
    monkeypatch.setenv("TOKEN", f"{bot_id}:" + token_urlsafe(25))
    monkeypatch.setattr(task, "BOT", "TaskSyncTestBot")
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(webhook.Bot, "__call__", send)
    main.counts.clear()
    return bot_id, secret, send


@pytest.fixture
def guest(setup_hook):
    bot_id, secret, send = setup_hook
    with TestClient(main.app, headers=WEB) as c:
        c.post("/api/guest")
        code = c.post("/api/link").json()["url"].split("=")[1]
        assert c.portal.call(service.confirm, code, bot_id)
        c.headers[SECRET] = secret
        yield c, bot_id, send


def tasks(c):
    return c.get("/api/tasks").json()["tasks"]


def test_validation(guest):
    c, tid, send = guest
    del c.headers[SECRET]
    assert c.post(PATH, json=message(tid, "/add test")).status_code == 403
    c.headers[SECRET] = "wrong"
    assert c.post(PATH, json={}).status_code == 403
    c.headers[SECRET] = os.environ["WEBHOOK_SECRET"]
    assert c.post(PATH, content=b"X" * 65537).status_code == 413
    assert c.post(PATH, content=b"{").status_code == 422
    for data in [
        {},
        {"update_id": 1},
        {"update_id": True, "message": {}},
        message(tid, "/tasks", -1),
    ]:
        assert c.post(PATH, json=data).status_code == 422
    fake = message(tid, "/tasks")
    fake["message"]["chat"]["id"] += 1
    assert c.post(PATH, json=fake).status_code == 422
    assert (
        c.post(PATH, json={}, headers={"Content-Type": "text/plain"}).status_code == 415
    )
    assert not send.await_count


def test_delivery(guest):
    c, tid, send = guest
    add = message(tid, "/add Из webhook")
    for _ in range(2):
        assert c.post(PATH, json=add).status_code == 200
    rows = tasks(c)
    assert len(rows) == 9 and rows[0]["title"] == "Из webhook"
    wait_for(lambda: send.await_count == 1)
    assert isinstance(send.await_args.args[0], SendMessage)
    assert send.await_args.args[0].chat_id == tid
    done = message(tid, f"/done {rows[0]['id']}", 2)
    assert c.post(PATH, json=done).is_success and tasks(c)[0]["is_completed"]
    c.put(f"/api/tasks/{rows[0]['id']}", json={"is_completed": False})
    assert c.post(PATH, json=done).is_success
    assert not tasks(c)[0]["is_completed"]
    assert c.post(PATH, json=message(tid + 1, "/add чужая", 3)).is_success
    assert len(tasks(c)) == 9


def test_concurrent(guest):
    c, tid, send = guest
    barrier = Barrier(6)

    def post(_):
        barrier.wait(timeout=10)
        return c.post(PATH, json=message(tid, "/add Одна")).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(post, range(6))) == [200] * 6
    assert len(tasks(c)) == 9
    wait_for(lambda: send.await_count == 1)


def test_database_rollback(guest, monkeypatch):
    c, tid, send = guest
    data = message(tid, "/add Повтор")
    original = service.create

    async def broken(*args, **kwargs):
        await original(*args, **kwargs)
        raise OperationalError("injected", {}, Exception())

    monkeypatch.setattr(service, "create", broken)
    assert c.post(PATH, json=data).status_code == 503
    assert c.portal.call(receipt, tid, 1) is None
    assert len(tasks(c)) == 8 and not send.await_count
    monkeypatch.setattr(service, "create", original)
    assert c.post(PATH, json=data).status_code == 200
    assert len(tasks(c)) == 9


def test_retry_restart(setup_hook):
    tid, secret, send = setup_hook
    send.side_effect = TelegramRetryAfter(
        method=SendMessage(chat_id=tid, text="test"), message="retry", retry_after=2
    )
    c = TestClient(main.app, headers={**WEB, SECRET: secret})
    with c:
        c.post("/api/guest")
        code = c.post("/api/link").json()["url"].split("=")[1]
        assert c.portal.call(service.confirm, code, tid)
        item = message(tid, "/add После рестарта")
        assert c.post(PATH, json=item).status_code == 200
        wait_for(lambda: c.portal.call(receipt, tid, 1).attempts == 1)
        assert len(tasks(c)) == 9
        assert c.post("/api/tasks", json={"title": "Web доступен"}).is_success
    send.side_effect = None
    with c:
        wait_for(lambda: c.portal.call(receipt, tid, 1).replies is None)
        assert send.await_count == 2
        assert c.post(PATH, json=item).is_success
        assert len(tasks(c)) == 10
        assert c.get("/health").json() == {"ok": True}


def test_disabled_and_missing_secret(monkeypatch):
    for mode, status in (("disabled", 404), ("polling", 404), ("webhook", 503)):
        monkeypatch.setenv("TELEGRAM_MODE", mode)
        monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
        monkeypatch.setattr(task, "BOT", "TaskSyncTestBot")
        main.counts.clear()
        with TestClient(main.app, headers=WEB) as c:
            assert c.post(PATH, json={}).status_code == status
            assert c.post("/api/guest").is_success and len(tasks(c)) == 8


def test_cloud_url_strips_driver_options():
    uri = cloud_url(
        "postgresql+asyncpg://example.test/db?sslmode=require&channel_binding=require"
    )
    assert uri == "postgresql+asyncpg://example.test/db"
    with pytest.raises(RuntimeError):
        cloud_url("sqlite+aiosqlite:///demo.db")


def test_pairing_via_dispatcher(setup_hook):
    tid, secret, send = setup_hook
    with TestClient(main.app, headers={**WEB, SECRET: secret}) as c:
        c.post("/api/guest")
        code = c.post("/api/link").json()["url"].split("=")[1]
        assert c.post(PATH, json=message(tid, "/start " + code)).is_success
        wait_for(lambda: send.await_count == 1)
        button = send.await_args.args[0].reply_markup.inline_keyboard[0][0]
        msg = message(tid, "confirm")["message"]
        callback = {
            "update_id": 2,
            "callback_query": {
                "id": "42",
                "from": msg["from"],
                "chat_instance": "demo",
                "message": msg,
                "data": button.callback_data,
            },
        }
        for _ in range(2):
            assert c.post(PATH, json=callback).is_success
        assert c.get("/api/tasks").json()["linked"]
        wait_for(lambda: send.await_count == 3)
        assert [x.args[0].__api_method__ for x in send.await_args_list] == [
            "sendMessage",
            "answerCallbackQuery",
            "editMessageText",
        ]


def test_polling_conflict(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from bot import bot

    monkeypatch.setenv("TELEGRAM_MODE", "polling")
    monkeypatch.setenv("TOKEN", "23:" + token_urlsafe(24))
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(
        bot.Bot,
        "get_webhook_info",
        AsyncMock(return_value=SimpleNamespace(url="https://example.test")),
    )
    polling = AsyncMock()
    monkeypatch.setattr(bot.Dispatcher, "start_polling", polling)
    with pytest.raises(SystemExit, match="Webhook configured"):
        asyncio.run(bot.poll())
    polling.assert_not_awaited()


def test_reset_discards_pending_list(guest):
    c, tid, send = guest
    send.side_effect = TimeoutError()
    assert c.post(PATH, json=message(tid, "/tasks")).is_success
    wait_for(lambda: c.portal.call(receipt, tid, 1).attempts == 1)
    assert c.post("/api/reset").is_success
    send.side_effect = None
    wait_for(lambda: c.portal.call(receipt, tid, 1).replies is None)
    assert send.await_count == 1
