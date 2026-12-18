import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

# Never migrate the developer's or deployment database.
tmp = tempfile.TemporaryDirectory()
os.environ.update(
    DATABASE_URL="sqlite+aiosqlite:///" + str(Path(tmp.name) / "test.db"),
    TOKEN="",
    BOT_USERNAME="",
    COOKIE_SECURE="0",
)
if os.getenv("TASKSYNC_TEST_POSTGRES") == "1":
    from pgserver import get_server

    postgres = get_server(Path(tmp.name) / "pgdata")
    os.environ["DATABASE_URL"] = postgres.get_uri()

from backend import main, service
from backend.routes import task
from backend.database.database import AsyncSessionLocal
from backend.models.models import User, Task
from bot import bot

headers = {"X-TaskSync": "1", "content-type": "application/json"}


@pytest.fixture(scope="module", autouse=True)
def migrate():
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    subprocess.run([sys.executable, "-m", "alembic", "check"], check=True)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)


@pytest.fixture
def client():
    main.counts.clear()
    with TestClient(main.app, headers=headers) as c:
        assert c.post("/api/guest").status_code == 200
        yield c


def rows(c):
    return c.get("/api/tasks").json()["tasks"]


def test_crud(client):
    assert len(rows(client)) == 8
    client.post("/api/guest")
    assert len(rows(client)) == 8
    path = "/api/tasks/" + str(
        client.post("/api/tasks", json={"title": " новая "}).json()["id"]
    )
    assert rows(client)[0]["title"] == "новая"
    client.put(
        path, json={"title": "тест", "deadline": "2028-02-29", "description": "123"}
    )
    assert rows(client)[0]["deadline"] == "2028-02-29"
    for done in [True, False]:
        client.put(path, json={"is_completed": done})
        assert rows(client)[0]["is_completed"] == done
    assert client.delete(path).is_success
    assert client.delete(path).status_code == 404


def test_isolation(client):
    tid = client.post("/api/tasks", json={"title": "private"}).json()["id"]
    original = client.cookies["tasksync"]
    client.cookies.clear()
    other = client
    assert other.get("/api/tasks").status_code == 401
    other.post("/api/guest")
    path = f"/api/tasks/{tid}"
    assert other.put(path, json={"is_completed": True}).status_code == 404
    assert other.delete(path).status_code == 404
    other.post("/api/reset")
    assert len(rows(other)) == 8
    client.cookies.clear()
    client.cookies.set("tasksync", original)
    assert rows(client)[0]["id"] == tid
    assert client.get("/users").status_code == 404
    assert client.get("/task/show/1").status_code == 404


async def expire(key, field):
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(User)
            .where(User.session_hash == service.digest(key))
            .values({field: service.now()})
        )
        await db.commit()


async def exists(tid):
    async with AsyncSessionLocal() as db:
        return bool(await db.scalar(select(Task).where(Task.id == tid)))


def test_expiry(client):
    tid = rows(client)[0]["id"]
    client.portal.call(expire, client.cookies["tasksync"], "expires")
    assert client.get("/api/tasks").status_code == 401
    client.portal.call(service.cleanup)
    assert not client.portal.call(exists, tid)
    client.post("/api/guest")
    assert len(rows(client)) == 8


def test_pairing(client, monkeypatch):
    assert client.post("/api/link").status_code == 409
    assert len(rows(client)) == 8
    monkeypatch.setattr(task, "BOT", "TaskSyncTestBot")

    def code():
        return client.post("/api/link").json()["url"].split("=")[1]

    call = client.portal.call
    old = code()
    client.portal.call(expire, client.cookies["tasksync"], "link_until")
    assert not call(service.confirm, old, 101)
    token = code()
    msg = MagicMock(text="/start " + token, answer=AsyncMock())
    call(bot.process_start_command, msg)
    assert not client.get("/api/tasks").json()["linked"]
    button = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    cb = MagicMock(data=button.callback_data, answer=AsyncMock())
    cb.from_user.id = 101
    cb.message.edit_text = AsyncMock()
    call(bot.connect, cb)
    assert client.get("/api/tasks").json()["linked"]
    assert not call(service.confirm, token, 202)
    call(bot.execute, 101, "add", "Из чата")
    item = rows(client)[0]
    assert item["title"] == "Из чата"
    client.put(f"/api/tasks/{item['id']}", json={"is_completed": True})
    assert "Из чата" in call(bot.execute, 101, "closed")
    call(bot.execute, 101, "open", str(item["id"]))
    assert not rows(client)[0]["is_completed"]
    client.post("/api/tasks", json={"title": "Из веба"})
    assert "Из веба" in call(bot.execute, 101, "all")
    assert "Из веба" not in call(bot.execute, 202, "all")
    client.post("/api/reset")
    assert not client.get("/api/tasks").json()["linked"]
    assert "Подключите" in call(bot.execute, 101, "all")


@pytest.mark.parametrize(
    "data",
    [
        {"title": "  "},
        {"title": "x" * 101},
        {"title": "a", "description": "x" * 501},
        {"title": "a", "deadline": "2026-02-29"},
        {"title": "a", "user_id": 1},
    ],
)
def test_bad_input(client, data):
    assert client.post("/api/tasks", json=data).status_code == 422


def test_limits(client, monkeypatch):
    monkeypatch.setattr(service, "MAX_TASKS", 8)
    assert client.post("/api/tasks", json={"title": "limit"}).status_code == 409
    assert client.post("/api/tasks", content="x" * 8200).status_code == 413
    assert client.post("/api/reset", headers={"x-tasksync": "0"}).status_code == 403
    assert (
        client.post("/api/reset", headers={"sec-fetch-site": "cross-site"}).status_code
        == 403
    )
    monkeypatch.setattr(main, "monotonic", lambda: 60)
    for _ in range(11):
        response = client.post("/api/guest")
    assert response.status_code == 429


def test_restart_and_secure_cookie(monkeypatch):
    main.counts.clear()
    monkeypatch.setenv("COOKIE_SECURE", "1")
    with TestClient(
        main.app, base_url="https://testserver", headers=headers
    ) as browser:
        cookie = browser.post("/api/guest").headers["set-cookie"].lower()
        assert all(v in cookie for v in ("secure", "httponly", "samesite=strict"))
        ident = browser.post("/api/tasks", json={"title": "После перезапуска"}).json()[
            "id"
        ]
    with browser:
        assert rows(browser)[0]["id"] == ident


def test_reissue(client, monkeypatch):
    monkeypatch.setattr(task, "BOT", "TaskSyncTestBot")

    def code():
        return client.post("/api/link").json()["url"].split("=")[1]

    first, second = code(), code()
    assert first != second
    assert not client.portal.call(service.confirm, first, 456)
    client.post("/api/reset")
    assert not client.portal.call(service.confirm, second, 456)


@pytest.mark.parametrize(
    "zone,expected",
    [
        ("UTC", "2026-12-31"),
        ("Asia/Krasnoyarsk", "2027-01-01"),
    ],
)
def test_local_seed_dates(client, monkeypatch, zone, expected):
    from datetime import datetime

    monkeypatch.setattr(service, "now", lambda: datetime(2026, 12, 31, 17, 0))
    client.cookies.clear()
    client.headers["X-Time-Zone"] = zone
    for route in ("/api/guest", "/api/reset"):
        assert client.post(route).is_success
        assert rows(client)[0]["deadline"] == expected
        assert (
            sum(
                not row["is_completed"] and row["deadline"] < expected
                for row in rows(client)
            )
            == 1
        )
    client.headers["X-Time-Zone"] = "../etc/passwd"
    assert client.post("/api/reset").status_code == 422
    assert rows(client)[0]["deadline"] == expected
