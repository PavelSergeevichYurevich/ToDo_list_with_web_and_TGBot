import os
import subprocess
import sys
import time
import shutil
import socket
from pathlib import Path
from urllib.request import urlopen
import pytest
from playwright.sync_api import sync_playwright, expect


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = dict(
        os.environ,
        DATABASE_URL="sqlite+aiosqlite:///"
        + str(tmp_path_factory.mktemp("browser") / "test.db"),
        COOKIE_SECURE="0",
        BOT_USERNAME="",
        TOKEN="",
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--port",
            str(port),
            "--no-access-log",
        ],
        env=env,
    )
    try:
        for _ in range(100):
            try:
                with urlopen(url + "/health", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        yield url
    finally:
        proc.terminate()
        proc.wait()


@pytest.mark.parametrize("width", [360, 768, 1440])
def test_browser(server, width):
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        p = browser.new_page(
            viewport={"width": width, "height": 900}, locale="ru-RU", timezone_id="UTC"
        )
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        def shot(name):
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if width != 768 and os.getenv("SCREENSHOTS"):
                p.screenshot(
                    path=f"docs/screenshots/{width}-{name}.png", full_page=True
                )

        def stats(*values):
            expect(p.locator("strong")).to_have_text(list(values))

        p.goto(server)
        stats("8", "6", "2", "1", "25%")
        shot("main")
        p.click("#telegram")
        shot("telegram")
        p.click("#link .cancel")
        p.click("#add")
        p.fill("[name=title]", "Сверить календарь")
        p.fill("textarea", "Запланировать встречу команды")
        shot("create")
        p.click("#editor .primary")
        stats("9", "7", "2", "1", "22%")
        row = p.locator("#list .row").first
        row.locator("[title=Редактировать]").click()
        p.fill("[name=title]", "Тест <img src=x>")
        p.click("#editor .primary")
        expect(row).to_contain_text("Тест <img src=x>")
        p.reload()
        expect(row).to_contain_text("Тест <img src=x>")
        p.fill("#query", "теСт")
        expect(p.locator("#list .row")).to_have_count(1)
        row.locator("input").check()
        stats("9", "6", "3", "1", "33%")
        p.click(".tabs [data-filter=Активные]")
        expect(p.locator("#empty")).to_be_visible()
        p.click(".tabs [data-filter=Выполненные]")
        row.locator("input").uncheck()
        stats("9", "7", "2", "1", "22%")
        p.click(".tabs [data-filter=Все]")
        row.locator("[title=Удалить]").click()
        p.click(".danger")
        stats("8", "6", "2", "1", "25%")
        p.fill("#query", "")
        p.click(".tabs [data-filter=Выполненные]")
        expect(p.locator("#list .row")).to_have_count(2)
        shot("completed")
        p.click(".tabs [data-filter=Все]")
        for n in range(7, -1, -1):
            row.locator("[title=Удалить]").click()
            p.click(".danger")
            expect(p.locator("#list .row")).to_have_count(n)
        stats("0", "0", "0", "0", "0%")
        expect(p.locator("#empty")).to_contain_text("Задач пока нет")
        p.click("#reset")
        p.click(".danger")
        stats("8", "6", "2", "1", "25%")
        assert not errors
        browser.close()
