"""Authenticated inbound updates. No Telegram I/O inside a task transaction."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
from datetime import timedelta
from hmac import compare_digest

from aiogram import Bot, Dispatcher
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import Message, Update, User
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.database.database import AsyncSessionLocal, engine
from backend.models.models import TelegramUpdate as Receipt, User as Guest
from backend.service import now
from bot.bot import router

log = logging.getLogger(__name__)
dispatcher = Dispatcher(disable_fsm=True)
dispatcher.include_router(router)
METHODS = {
    cls.__api_method__: cls
    for cls in (SendMessage, EditMessageText, AnswerCallbackQuery)
}
MAX_BYTES = 65536


class RecordingBot(Bot):
    """Per-request adapter for the existing Aiogram shortcuts."""

    def __init__(self, client, username):
        super().__init__(client.token, session=client.session)
        self.username = username
        self.calls = []

    async def me(self):
        # Command filters may resolve @mentions. Never call getMe here.
        return User(
            id=self.id, first_name="TaskSync", username=self.username, is_bot=True
        )

    async def __call__(self, method, request_timeout=None):
        name = method.__api_method__
        if name not in METHODS:
            raise ValueError("Unsupported outbound method")
        args = method.model_dump(
            mode="json",
            exclude_none=True,
            include={
                "text",
                "chat_id",
                "message_id",
                "reply_markup",
                "callback_query_id",
            },
        )
        self.calls.append([name, args])
        return True


async def parse_update(request, secret):
    supplied = request.headers.getlist("x-telegram-bot-api-secret-token")
    if len(supplied) != 1 or not compare_digest(supplied[0].encode(), secret.encode()):
        raise HTTPException(403)
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413)
        body.extend(chunk)
    try:
        data = json.loads(body)
        if (
            not isinstance(data, dict)
            or type(data.get("update_id")) is not int
            or not 0 <= data["update_id"] < 2**63
        ):
            raise ValueError
        event = Update.model_validate(data)
        if sum(v is not None for k, v in event if k != "update_id") != 1:
            raise ValueError
        if not (event.message or event.callback_query):
            raise ValueError
        callback = event.callback_query
        message = callback.message if callback else event.message
        sender = callback.from_user if callback else message.from_user
        if not isinstance(message, Message) or message.chat.type != "private":
            return None
        if not sender or not 0 < sender.id < 2**53 or sender.id != message.chat.id:
            raise ValueError
        if sender.is_bot or (not callback and not message.text):
            return None
        return event
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise HTTPException(422, "Invalid update") from None


class Webhook:
    def __init__(self, username):
        self.secret = os.environ["WEBHOOK_SECRET"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{32,256}", self.secret):
            raise ValueError("Invalid secret format")
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", os.environ["PUBLIC_BASE_URL"]):
            raise ValueError("Invalid public origin")
        self.username = username
        self.client = Bot(os.environ["TOKEN"])
        self.bot_id = self.client.id
        # A database dump alone must not reveal pending task lists or link codes.
        key = hashlib.sha256(
            b"tasksync-outbox-v1:" + self.client.token.encode()
        ).digest()
        self.cipher = Fernet(base64.urlsafe_b64encode(key))
        self.wake = asyncio.Event()

    def seal(self, calls, binding):
        return (
            self.cipher.encrypt(json.dumps([binding, calls]).encode())
            if calls
            else None
        )

    async def receive(self, request):
        event = await parse_update(request, self.secret)
        if event is not None:
            try:
                await self.apply(event)
            except Exception:
                log.error("Update transaction failed. Awaiting redelivery.")
                raise HTTPException(503, "Retry later") from None
            self.wake.set()
        return {"ok": True}

    async def apply(self, event):
        insert = pg_insert if engine.dialect.name == "postgresql" else sqlite_insert
        async with AsyncSessionLocal.begin() as db:
            # The unique key serializes concurrent duplicates, including across restarts.
            receipt = await db.scalar(
                insert(Receipt)
                .values(
                    bot_id=self.bot_id,
                    update_id=event.update_id,
                    received=now(),
                    attempts=0,
                )
                .on_conflict_do_nothing(index_elements=["bot_id", "update_id"])
                .returning(Receipt)
            )
            if receipt is None:
                return
            recording = RecordingBot(self.client, self.username)
            await dispatcher.feed_update(recording, event, db=db)
            if recording.calls:
                receipt.replies = self.seal(recording.calls, db.info.get("binding"))
                receipt.due = now()

    async def still_linked(self, binding):
        if not binding:
            return True
        key, tid = binding
        async with AsyncSessionLocal() as db:
            return bool(
                await db.scalar(
                    select(Guest.id).where(
                        Guest.session_hash == key,
                        Guest.telegram_id == tid,
                        Guest.expires > now(),
                    )
                )
            )

    async def deliver_one(self):
        """Return seconds until next work, zero to continue, or None when idle."""
        async with AsyncSessionLocal.begin() as db:
            row = await db.scalar(
                select(Receipt)
                .where(Receipt.bot_id == self.bot_id, Receipt.due.is_not(None))
                .order_by(Receipt.due, Receipt.received)
                .limit(1)
            )
            if row is None:
                return None
            delay = (row.due - now()).total_seconds()
            if delay > 0:
                return delay
            # A bounded lease survives a crash during network I/O.
            identity = (
                Receipt.bot_id == self.bot_id,
                Receipt.update_id == row.update_id,
            )
            lease = now() + timedelta(seconds=45)
            result = await db.execute(
                update(Receipt)
                .where(*identity, Receipt.due == row.due)
                .values(due=lease)
                .execution_options(synchronize_session=False)
            )
            if not result.rowcount:
                return 0

        retry = None
        binding, calls = None, []
        try:
            binding, calls = json.loads(self.cipher.decrypt(row.replies))
            if row.received + timedelta(
                hours=24
            ) <= now() or not await self.still_linked(binding):
                calls = []
            else:
                name, args = calls[0]
                await self.client(METHODS[name](**args), request_timeout=12)
        except InvalidToken:
            log.warning("Pending reply unreadable after key rotation.")
        except (TelegramBadRequest, TelegramForbiddenError):
            log.warning("Telegram rejected a reply permanently.")
        except TelegramRetryAfter as error:
            retry = max(1, error.retry_after)
        except Exception:
            retry = min(300, 2 ** min(9, row.attempts + 1))
            log.warning("Telegram unavailable. Reply scheduled for retry.")
        if retry is None:
            calls = calls[1:]
        due = now() + timedelta(seconds=retry or 0) if calls else None
        if due and due >= row.received + timedelta(hours=24):
            calls, due = [], None
        async with AsyncSessionLocal.begin() as db:
            await db.execute(
                update(Receipt)
                .where(*identity, Receipt.due == lease)
                .values(
                    replies=self.seal(calls, binding),
                    due=due,
                    attempts=row.attempts + 1 if retry else 0,
                )
            )
        return 0

    async def run(self):
        # Inspect durable work on startup. Empty queues do not poll Neon.
        while True:
            self.wake.clear()
            try:
                delay = await self.deliver_one()
                if delay != 0:
                    await asyncio.wait_for(self.wake.wait(), timeout=delay)
            except TimeoutError:
                continue
            except Exception:
                log.warning("Reply queue temporarily unavailable.")
                await asyncio.sleep(5)
