from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import JSON, String
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, UTCDateTime, utc_now
from app.models.enums import ConversationState, enum_column
from app.models.message import Message

if TYPE_CHECKING:
    from app.models.ticket import Ticket


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    draft_data: Mapped[dict[str, str | None]] = mapped_column(
        MutableDict.as_mutable(JSON), default=dict
    )
    state: Mapped[ConversationState] = mapped_column(
        enum_column(ConversationState, "conversation_state"),
        server_default=ConversationState.COLLECTING.value,
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        order_by=lambda: (Message.created_at, Message.id),
    )
    ticket: Mapped["Ticket | None"] = relationship(back_populates="conversation")
