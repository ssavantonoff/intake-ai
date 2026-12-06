import json

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Conversation, Message
from app.models.enums import ConversationState
from app.schemas.chat import MessageCreate
from app.schemas.ticket import TicketDraft


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self) -> Conversation:
        conversation = Conversation()
        self.session.add(conversation)
        self.session.flush()
        return conversation

    def get_by_id(self, conversation_id: str) -> Conversation | None:
        return self.session.get(Conversation, conversation_id)

    def update_draft(
        self, conversation_id: str, draft: TicketDraft, *, metadata: dict[str, list[str] | bool | None] | None = None,
    ) -> Conversation | None:
        fields = draft.model_dump(mode="json", exclude_unset=True)
        if not fields and not metadata:
            return self.get_by_id(conversation_id)

        json_arguments = []
        for field, value in fields.items():
            json_arguments.extend((f"$.{field}", value))

        removed = []
        for field, value in (metadata or {}).items():
            if value is None:
                removed.append(f"$.{field}")
            else:
                json_arguments.extend((f"$.{field}", func.json(json.dumps(value))))

        # Применяем поля к текущему JSON в SQLite в рамках одного UPDATE.
        draft_data = Conversation.draft_data
        if json_arguments:
            draft_data = func.json_set(draft_data, *json_arguments)
        if removed:
            draft_data = func.json_remove(draft_data, *removed)
        statement = (
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(draft_data=draft_data)
            .execution_options(synchronize_session=False)
        )
        self.session.execute(statement)
        return self.session.get(Conversation, conversation_id, populate_existing=True)

    def update_state(self, conversation_id: str, state: ConversationState) -> Conversation | None:
        conversation = self.get_by_id(conversation_id)
        if conversation is not None:
            conversation.state = state
            self.session.flush()
        return conversation

    def add_message(self, conversation_id: str, data: MessageCreate) -> Message:
        message = Message(conversation_id=conversation_id, role=data.role, content=data.content)
        self.session.add(message)
        self.session.flush()
        return message

    def list_messages(self, conversation_id: str) -> list[Message]:
        query = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
        return list(self.session.scalars(query))

    def recent_messages(self, conversation_id: str, limit: int) -> list[Message]:
        query = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        return list(reversed(list(self.session.scalars(query))))
