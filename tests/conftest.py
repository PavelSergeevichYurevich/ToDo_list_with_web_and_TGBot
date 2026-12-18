import os, subprocess, sys, tempfile
from pathlib import Path
import pytest

# Never migrate the developer's or deployment database.
tmp = tempfile.TemporaryDirectory()
os.environ.update(
    DATABASE_URL="sqlite+aiosqlite:///" + str(Path(tmp.name) / "test.db"),
    TELEGRAM_MODE="polling",
    REQUIRE_DB_TLS="0",
    RENDER="false",
    WEBHOOK_SECRET="",
    PUBLIC_BASE_URL="",
    TOKEN="",
    BOT_USERNAME="",
    COOKIE_SECURE="0",
)
if os.getenv("TASKSYNC_TEST_POSTGRES") == "1":
    from pgserver import get_server

    postgres = get_server(Path(tmp.name) / "pgdata")
    os.environ["DATABASE_URL"] = postgres.get_uri()


@pytest.fixture(scope="session", autouse=True)
def migrate():
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    subprocess.run([sys.executable, "-m", "alembic", "check"], check=True)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
