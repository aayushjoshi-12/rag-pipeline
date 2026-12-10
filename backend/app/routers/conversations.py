from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation
from app.routers.auth_deps import Principal, require
from app.routers.deps import get_session
from app.schema.chat import SourceOut
from app.schema.conversations import (
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationRename,
    MessageOut,
)
from app.services import conversations
from app.services.auth.permissions import Permission

router = APIRouter(tags=["chat"])

User = Annotated[Principal, Depends(require(Permission.CHAT_USE))]
Session = Annotated[AsyncSession, Depends(get_session)]
_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "No such conversation of yours."}}


def owner_of(principal: Principal) -> conversations.Owner:
    return conversations.Owner(principal.user_id, principal.api_key_id)


async def owned_or_404(
    session: AsyncSession, conversation_id: uuid.UUID, principal: Principal
) -> Conversation:
    conv = await conversations.get(session, conversation_id, owner_of(principal))
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "conversation not found")
    return conv


def _out(conv: Conversation) -> ConversationOut:
    return ConversationOut(
        id=conv.id, title=conv.title, created_at=conv.created_at, updated_at=conv.updated_at
    )


@router.get("/conversations", response_model=list[ConversationOut], summary="List your conversations, latest first")
async def list_conversations(principal: User, session: Session) -> list[ConversationOut]:
    return [_out(c) for c in await conversations.list_for(session, owner_of(principal))]


@router.post(
    "/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Start a conversation",
)
async def create_conversation(body: ConversationCreate, principal: User, session: Session) -> ConversationOut:
    return _out(await conversations.create(session, owner_of(principal), body.title))


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    responses=_NOT_FOUND,
    summary="A conversation with every turn",
)
async def get_conversation(conversation_id: uuid.UUID, principal: User, session: Session) -> ConversationDetail:
    conv = await owned_or_404(session, conversation_id, principal)
    return ConversationDetail(
        **_out(conv).model_dump(),
        messages=[
            MessageOut(
                role="user" if m.role == "user" else "assistant",
                content=m.content,
                sources=[SourceOut.model_validate(s) for s in m.sources or []],
                trace_id=m.trace_id,
                created_at=m.created_at,
            )
            for m in await conversations.messages(session, conv.id)
        ],
    )


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationOut,
    responses=_NOT_FOUND,
    summary="Rename a conversation",
)
async def rename_conversation(
    conversation_id: uuid.UUID, body: ConversationRename, principal: User, session: Session
) -> ConversationOut:
    conv = await owned_or_404(session, conversation_id, principal)
    return _out(await conversations.rename(session, conv, body.title))


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
    summary="Delete a conversation and its messages",
)
async def delete_conversation(conversation_id: uuid.UUID, principal: User, session: Session) -> Response:
    conv = await owned_or_404(session, conversation_id, principal)
    await conversations.remove(session, conv)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
