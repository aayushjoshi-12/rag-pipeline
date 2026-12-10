"""Chat threads in Postgres. Every read and write is scoped to its ``Owner``; a thread that is not yours
looks exactly like one that does not exist."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message, utcnow
from app.services.qa import Turn

logger = logging.getLogger(__name__)

TITLE_CHARS = 80
LIST_LIMIT = 200


@dataclass(frozen=True)
class Owner:
    user_id: uuid.UUID | None
    api_key_id: uuid.UUID | None = None


def title_from(question: str) -> str:
    text = " ".join(question.split())
    return text if len(text) <= TITLE_CHARS else text[: TITLE_CHARS - 1].rstrip() + "…"


def _owned(owner: Owner) -> tuple[Any, Any]:
    # ``== None`` renders as IS NULL
    return Conversation.user_id == owner.user_id, Conversation.api_key_id == owner.api_key_id


async def list_for(session: AsyncSession, owner: Owner) -> list[Conversation]:
    q = (
        select(Conversation)
        .where(*_owned(owner))
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(LIST_LIMIT)
    )
    return list((await session.execute(q)).scalars())


async def get(
    session: AsyncSession, conversation_id: uuid.UUID, owner: Owner, *, lock: bool = False
) -> Conversation | None:
    q = select(Conversation).where(Conversation.id == conversation_id, *_owned(owner))
    if lock:
        q = q.with_for_update()
    return (await session.execute(q)).scalar_one_or_none()


async def create(session: AsyncSession, owner: Owner, title: str = "") -> Conversation:
    conv = Conversation(user_id=owner.user_id, api_key_id=owner.api_key_id, title=title_from(title))
    session.add(conv)
    await session.commit()
    return conv


async def rename(session: AsyncSession, conv: Conversation, title: str) -> Conversation:
    conv.title = title_from(title)  # not activity: the thread keeps its place in the list
    await session.commit()
    return conv


async def remove(session: AsyncSession, conv: Conversation) -> None:
    await session.execute(delete(Conversation).where(Conversation.id == conv.id))
    await session.commit()


async def messages(session: AsyncSession, conversation_id: uuid.UUID) -> list[Message]:
    q = select(Message).where(Message.conversation_id == conversation_id).order_by(Message.position)
    return list((await session.execute(q)).scalars())


async def recent_turns(session: AsyncSession, conversation_id: uuid.UUID, limit: int) -> list[Turn]:
    """The last ``limit`` question/answer pairs, oldest first."""
    if limit <= 0:
        return []
    q = (
        select(Message.role, Message.content)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.position.desc())
        .limit(limit * 2)
    )
    turns: list[Turn] = []
    question: str | None = None
    for role, content in reversed((await session.execute(q)).all()):
        if role == "user":
            question = content
        elif question is not None:
            turns.append(Turn(question, content))
            question = None
    return turns


async def append_turn(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    owner: Owner,
    *,
    question: str,
    answer: str,
    sources: list[dict[str, Any]],
    trace_id: uuid.UUID | None,
) -> bool:
    """Store one finished turn. ``False`` (never an exception) if it could not be saved: the caller already
    has an answer that was paid for and must still deliver it."""
    try:
        conv = await get(session, conversation_id, owner, lock=True)  # serialises concurrent turns
        if conv is None:  # deleted while the answer was being written
            await session.rollback()
            return False
        last = await session.scalar(
            select(func.max(Message.position)).where(Message.conversation_id == conversation_id)
        )
        first = 0 if last is None else last + 1
        session.add_all(
            [
                Message(conversation_id=conversation_id, position=first, role="user", content=question),
                Message(
                    conversation_id=conversation_id,
                    position=first + 1,
                    role="assistant",
                    content=answer,
                    sources=sources,
                    trace_id=trace_id,
                ),
            ]
        )
        conv.title = conv.title or title_from(question)
        conv.updated_at = utcnow()
        await session.commit()
        return True
    except Exception:
        logger.warning("could not save chat turn", exc_info=True)
        try:
            await session.rollback()
        except Exception:
            logger.debug("rollback after a failed turn save also failed", exc_info=True)
        return False
