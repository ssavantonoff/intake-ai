from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import ClientChatSession, Conversation
from app.models.enums import ConversationState


class ChatSessionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, token_hash: str) -> ClientChatSession | None:
        return self.session.get(ClientChatSession, token_hash)

    def create(self, *, token_hash: str, csrf_token: str, conversation_id: str) -> ClientChatSession:
        record = ClientChatSession(
            token_hash=token_hash, csrf_token=csrf_token, conversation_id=conversation_id
        )
        self.session.add(record)
        self.session.flush()
        return record

    def advance(
        self,
        *,
        token_hash: str,
        conversation_id: str,
        revision: int,
        phone_needs_correction: bool = False,
        next_conversation_id: str | None = None,
    ) -> bool:
        statement = update(ClientChatSession).where(
            ClientChatSession.token_hash == token_hash,
            ClientChatSession.revision == revision,
            ClientChatSession.conversation_id == conversation_id,
        )
        if next_conversation_id is None:
            collecting = select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.state == ConversationState.COLLECTING
            )
            statement = statement.where(collecting.exists())
        result = self.session.execute(
            statement.values(
                conversation_id=next_conversation_id or conversation_id,
                revision=revision + 1,
                phone_needs_correction=phone_needs_correction,
            ).execution_options(synchronize_session=False)
        )
        return result.rowcount == 1
