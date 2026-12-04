from datetime import datetime
from typing import Annotated

from pydantic import UUID4, BaseModel, ConfigDict, StringConstraints

from app.models.enums import ConversationState, MessageRole
from app.schemas.ticket import TicketDraft


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID4
    draft_data: TicketDraft
    state: ConversationState
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    role: MessageRole
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class MessageRead(MessageCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: UUID4
    created_at: datetime
