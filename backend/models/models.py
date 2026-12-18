from typing import List, Optional
from datetime import datetime, timezone
from sqlalchemy import Index, ForeignKey, BigInteger, String, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from ..database.database import Base


class User(Base):
    session_hash: Mapped[Optional[str]] = mapped_column(String(64))
    expires: Mapped[Optional[datetime]] = mapped_column(index=True)
    link_hash: Mapped[Optional[str]] = mapped_column(String(64))
    link_until: Mapped[Optional[datetime]]
    __tablename__ = "user"
    __table_args__ = (
        Index("uq_user_link_hash", "link_hash", unique=True),
        Index("uq_user_session_hash", "session_hash", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=True
    )
    username: Mapped[str] = mapped_column(String(50), unique=True)
    hashed_password: Mapped[str]

    tasks: Mapped[List["Task"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )


class Task(Base):
    __tablename__ = "task"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(100))  # переименовали 'task' в 'title'
    description: Mapped[Optional[str]] = mapped_column(
        String(500)
    )  # 'describe' -> 'description'

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    deadline: Mapped[Optional[datetime]] = mapped_column(
        DateTime
    )  # 'ex_date' -> 'deadline'

    is_completed: Mapped[bool] = mapped_column(default=False)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    user: Mapped["User"] = relationship(back_populates="tasks")


class TelegramUpdate(Base):
    """Receipt stays after delivery. Only pending replies contain encrypted data."""

    __tablename__ = "telegram_update"
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    received: Mapped[datetime]
    replies: Mapped[Optional[bytes]]
    due: Mapped[Optional[datetime]] = mapped_column(index=True)
    attempts: Mapped[int]
