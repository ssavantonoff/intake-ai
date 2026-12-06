from datetime import datetime
from typing import Annotated

from pydantic import UUID4, BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import ConversationState, MessageRole
from app.schemas.ticket import TicketDraft

MessageContent = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID4
    draft_data: TicketDraft
    state: ConversationState
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    role: MessageRole
    content: MessageContent


class MessageRead(MessageCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: UUID4
    created_at: datetime


class ChatMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: MessageContent


class ChatMessageRead(MessageCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime


class ChatDraftPreview(BaseModel):
    conversation_id: UUID4
    fields: TicketDraft
    revision: int
    missing_fields: list[str]
    processing: bool = False
    awaiting_device_model: bool = False


class ChatRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: Annotated[int, Field(strict=True, ge=0)]


class EditableDraft(TicketDraft):
    model_config = ConfigDict(extra="forbid")


class ChatDraftUpdate(ChatRevisionRequest):
    fields: EditableDraft


class ChatHistory(BaseModel):
    messages: list[ChatMessageRead]
    state: ConversationState
    ticket_id: int | None = None
    csrf_token: str
    draft: ChatDraftPreview | None = None


class ChatReply(BaseModel):
    message: str
    state: ConversationState
    ticket_id: int | None = None
    draft: ChatDraftPreview | None = None
