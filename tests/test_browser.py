import os
import re
from datetime import datetime, timezone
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
def server(tmp_path_factory, request):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    controlled = getattr(request, "param", False)
    root = tmp_path_factory.mktemp("browser")
    clock = root / "clock"
    clock.write_text("2026-01-01T00:00:00")
    env = dict(
        os.environ,
        DATABASE_URL="sqlite+aiosqlite:///" + str(root / "test.db"),
        COOKIE_SECURE="0",
        BOT_USERNAME="TaskSyncTestBot" if controlled else "",
        TOKEN="",
        TELEGRAM_MODE="polling" if controlled else "disabled",
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
    )
    # Only the test process can advance server time. No HTTP test endpoints.
    runner = ["-m", "uvicorn", "backend.main:app"]
    if controlled:
        runner = [
            "-c",
            """
from datetime import datetime
from pathlib import Path
import sys, uvicorn
from backend import service
from backend.main import app
clock = Path(sys.argv[1])
service.now = lambda: datetime.fromisoformat(clock.read_text())
uvicorn.run(app, port=int(sys.argv[3]), access_log=False)
""",
            str(clock),
        ]
    proc = subprocess.Popen(
        [
            sys.executable,
            *runner,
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
        yield (url, clock, env) if controlled else url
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


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        yield browser
        browser.close()


@pytest.mark.parametrize("server", [True], indirect=True)
@pytest.mark.parametrize(
    "zone,instant",
    [
        ("UTC", "2026-12-31T23:59:55"),
        ("Asia/Krasnoyarsk", "2026-12-31T16:59:55"),
    ],
)
def test_local_midnight(server, chromium, zone, instant):
    url, clock, _ = server
    clock.write_text(instant)
    page = chromium.new_page(timezone_id=zone, locale="ru-RU")
    page.clock.install(
        time=datetime.fromisoformat(instant).replace(tzinfo=timezone.utc)
    )
    page.goto(url)
    overdue = page.locator("strong").nth(3)
    expect(overdue).to_have_text("1")
    expect(page.locator("time")).to_contain_text("31 декабря")
    page.click("nav [data-filter=Сегодня]")
    expect(page.locator(".title")).to_have_text(
        ["Подготовить коммерческое предложение"]
    )
    clock.write_text("2027-01-01T00:00:02" if zone == "UTC" else "2026-12-31T17:00:02")
    page.clock.fast_forward(7000)
    expect(page.locator("time")).to_contain_text("1 января")
    expect(overdue).to_have_text("2")
    expect(page.locator(".title")).to_have_text(["Согласовать встречу с клиентом"])
    page.reload()
    expect(overdue).to_have_text("2")
    page.click("#reset")
    page.click(".danger")
    expect(overdue).to_have_text("1")
    expect(page.locator(".row .date").first).to_have_text("Сегодня")
    # A new guest after local midnight must also start on January 1.
    page.context.clear_cookies()
    page.reload()
    expect(overdue).to_have_text("1")
    expect(page.locator(".row .date").first).to_have_text("Сегодня")
    page.close()


def confirm_in_test_db(env, code, instant):
    # Exercise the bot's real atomic confirmation without Telegram or a test route.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio, sys
from datetime import datetime
from backend import service
service.now = lambda: datetime.fromisoformat(sys.argv[1])
print(asyncio.run(service.confirm(sys.stdin.read(), 123456)))
""",
            instant,
        ],
        env=env,
        input=code,
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout.strip() == "True"


@pytest.mark.parametrize("server", [True], indirect=True)
def test_telegram_browser(server, chromium):
    url, clock, env = server
    clock.write_text("2027-02-01T12:00:00")
    page = chromium.new_page(service_workers="block")
    external = []

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            external.append(route.request.url.split("?")[0])
            route.abort()

    page.context.route("**/*", local_only)
    page.clock.install()
    page.goto(url)
    expect(page.locator("strong").first).to_have_text("8")
    page.click("#telegram")
    generate = page.locator("#generate")
    anchor = page.locator("#link a")

    def issue():
        generate.click()
        expect(anchor).to_be_visible()
        match = re.fullmatch(
            r"https://t\.me/TaskSyncTestBot\?start=([A-Za-z0-9_-]{32})",
            anchor.get_attribute("href"),
        )
        assert match
        return match[1]

    first = issue()
    clock.write_text("2027-02-01T12:05:01")
    page.clock.fast_forward(301000)
    expect(generate).to_be_visible()
    expect(anchor).to_be_hidden()
    assert anchor.get_attribute("href") is None
    expect(page.locator("#info")).to_contain_text("истёк")
    assert not confirm_in_test_db(env, first, clock.read_text())
    second = issue()
    assert first != second
    assert confirm_in_test_db(env, second, clock.read_text())
    assert not confirm_in_test_db(env, second, clock.read_text())
    page.clock.fast_forward(16000)
    expect(page.locator("#info")).to_contain_text("Telegram подключён")
    expect(generate).to_be_hidden()
    expect(anchor).to_be_hidden()
    # A linked but idle tab must not keep the free service awake.
    page.evaluate("""() => {
      const fetch = window.fetch;
      window.taskReads = 0;
      window.fetch = (...args) => {
        if (args[0] === "/api/tasks") window.taskReads++;
        return fetch(...args);
      };
    }""")
    page.clock.fast_forward(301000)
    page.clock.fast_forward(30000)
    assert page.evaluate("window.taskReads") == 0
    page.click("#link .cancel")
    with page.expect_response("**/api/tasks"):
        page.clock.fast_forward(16000)
    page.click("#reset")
    with page.expect_response("**/api/tasks") as refreshed:
        page.click(".danger")
    assert refreshed.value.json()["linked"] is False
    page.click("#telegram")
    expect(generate).to_be_visible()
    expect(page.locator("#info")).to_contain_text("Управляйте задачами")
    assert external == []
    page.close()
