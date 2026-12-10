from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schema.chat import SourceOut


class ConversationCreate(BaseModel):
    #: Blank = taken from the first question.
    title: str = Field(default="", max_length=4000)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    #: Last time a turn was added (UTC).
    updated_at: datetime


class MessageOut(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    #: Assistant messages: the passages the answer cites (``[n]`` = position n). Empty for questions.
    sources: list[SourceOut]
    trace_id: uuid.UUID | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
