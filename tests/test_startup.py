"""Integration checks with real Uvicorn processes and a local-only transport."""

import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from secrets import token_urlsafe, randbelow

import httpx

HEADERS = {"X-TaskSync": "1", "Content-Type": "application/json"}


@contextmanager
def process(cmd, env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(cmd, env=dict(env, PORT=str(port)))
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", headers=HEADERS, trust_env=False
        ) as client:
            for _ in range(300):
                assert proc.poll() is None
                try:
                    if client.get("/live").is_success:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            assert client.get("/health").json() == {"ok": True}
            yield client
    finally:
        proc.terminate()
        proc.wait(timeout=15)


def test_cloud_script():
    env = dict(os.environ, TELEGRAM_MODE="disabled")
    with process(["sh", "startup.sh"], env) as c:
        cookie = c.post("/api/guest")
        assert "secure" in cookie.headers["set-cookie"].lower()
        assert c.post("/telegram/webhook", json={}).status_code == 404
        c.headers["cookie"] = "tasksync=" + cookie.cookies["tasksync"]
        assert c.post("/api/tasks", json={"title": "cloud-start"}).status_code == 201
    with process(["sh", "startup.sh"], env) as c:
        c.headers["cookie"] = "tasksync=" + cookie.cookies["tasksync"]
        assert c.get("/api/tasks").json()["tasks"][0]["title"] == "cloud-start"


MOCK_SERVER = """
import os,uvicorn
from pathlib import Path
from aiogram import Bot
async def fake(self,method,**kwargs):
    if os.environ["FAIL"]=="1":
        Path(os.environ["MARKER"]).write_text("failed")
        raise TimeoutError
    Path(os.environ["MARKER"]).write_text("sent")
    return True
Bot.__call__=fake
uvicorn.run("backend.main:app",port=int(os.environ["PORT"]),access_log=False)
"""


def test_retry_new_process(tmp_path):
    marker = tmp_path / "delivery"
    tid = randbelow(800000) + 100000
    env = dict(
        os.environ,
        TELEGRAM_MODE="webhook",
        BOT_USERNAME="TaskSyncTestBot",
        PUBLIC_BASE_URL="https://example.test",
        TOKEN=f"{tid}:" + token_urlsafe(24),
        WEBHOOK_SECRET=token_urlsafe(32),
        MARKER=str(marker),
        FAIL="1",
    )
    cmd = [sys.executable, "-c", MOCK_SERVER]
    headers = {"X-Telegram-Bot-Api-Secret-Token": env["WEBHOOK_SECRET"]}
    event = {
        "update_id": 1,
        "message": {
            "message_id": 1,
            "date": 1700000000,
            "text": "/start",
            "from": {"id": tid, "first_name": "Demo", "is_bot": False},
            "chat": {"id": tid, "type": "private"},
        },
    }
    with process(cmd, env) as c:
        assert c.post("/telegram/webhook", json=event, headers=headers).is_success
        for _ in range(100):
            if marker.exists():
                break
            time.sleep(0.05)
        assert marker.read_text() == "failed"
        time.sleep(0.3)
    env["FAIL"] = "0"
    with process(cmd, env):
        for _ in range(150):
            if marker.read_text() == "sent":
                break
            time.sleep(0.05)
        assert marker.read_text() == "sent"
