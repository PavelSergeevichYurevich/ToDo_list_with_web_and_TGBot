import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
DATABASE_URL = (
    os.getenv("DATABASE_URL") or f"sqlite+aiosqlite:///{ROOT}/backend/demo.db"
)
for prefix in ("postgres://", "postgresql://"):
    if DATABASE_URL.startswith(prefix):
        DATABASE_URL = DATABASE_URL.replace(prefix, "postgresql+asyncpg://", 1)


def cloud_url(value):
    """Accept Neon's direct URI, enforcing certificate and hostname validation."""
    try:
        url = make_url(value)
        if url.drivername != "postgresql+asyncpg" or not url.host or not url.database:
            raise ValueError
        return url.set(query={"ssl": "verify-full"}).render_as_string(
            hide_password=False
        )
    except Exception:
        raise RuntimeError("Invalid cloud PostgreSQL configuration") from None


if os.getenv("RENDER") == "true" or os.getenv("REQUIRE_DB_TLS") == "1":
    DATABASE_URL = cloud_url(DATABASE_URL)

engine = create_async_engine(DATABASE_URL, pool_pre_ping=True, hide_parameters=True)
if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def set_sqlite_pragma(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")


AsyncSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass
