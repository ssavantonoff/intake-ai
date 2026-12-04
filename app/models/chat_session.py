from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ClientChatSession(Base):
    __tablename__ = "client_chat_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    csrf_token: Mapped[str] = mapped_column(String(43))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), unique=True)
    revision: Mapped[int] = mapped_column(default=0)
    phone_needs_correction: Mapped[bool] = mapped_column(default=False)
