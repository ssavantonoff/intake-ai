from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import create_database
from app.models import Ticket
from app.models.enums import ConversationState, TicketCategory, TicketPriority, TicketStatus
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.repositories.users import UserRepository
from app.schemas.chat import ConversationRead, MessageCreate, MessageRead
from app.schemas.ticket import TicketCreate, TicketDraft, TicketRead, TicketStatusUpdate


def test_create_and_read_ticket(data_session: Session, ticket_fields: dict[str, str]) -> None:
    conversation = ConversationRepository(data_session).create()
    tickets = TicketRepository(data_session)
    ticket_data = TicketCreate(conversation_id=conversation.id, **ticket_fields)
    ticket = tickets.create(ticket_data)
    ticket_id = ticket.id

    data_session.expire_all()

    saved = tickets.get_by_id(ticket_id)
    assert saved is not None
    assert tickets.get_by_conversation_id(conversation.id) is saved
    assert conversation.ticket is saved
    assert saved.conversation is conversation
    result = TicketRead.model_validate(saved)
    assert result.id == ticket_id
    assert result.conversation_id == UUID(conversation.id)
    assert result.phone == ticket_fields["phone"]
    assert result.status is TicketStatus.NEW
    assert result.priority is TicketPriority.UNSPECIFIED


def test_update_ticket_status(data_session: Session, ticket_fields: dict[str, str]) -> None:
    conversation = ConversationRepository(data_session).create()
    tickets = TicketRepository(data_session)
    ticket = tickets.create(TicketCreate(conversation_id=conversation.id, **ticket_fields))
    old_updated_at = datetime(2026, 1, 1, tzinfo=UTC)
    ticket.updated_at = old_updated_at
    data_session.flush()

    update = TicketStatusUpdate(status="in_progress")
    assert tickets.update_status(ticket.id, update.status) is ticket
    data_session.refresh(ticket)
    assert ticket.status is TicketStatus.IN_PROGRESS
    assert ticket.updated_at > old_updated_at
    assert tickets.get_by_id(ticket.id + 1) is None
    assert tickets.update_status(ticket.id + 1, update.status) is None


def test_ticket_filters_sorting_and_pagination(
    data_session: Session, ticket_fields: dict[str, str]
) -> None:
    conversations = ConversationRepository(data_session)
    tickets = TicketRepository(data_session)
    baseline = datetime(2026, 1, 1, tzinfo=UTC)

    def create_ticket(
        category: TicketCategory, priority: TicketPriority, status: TicketStatus, day: int
    ) -> Ticket:
        conversation = conversations.create()
        fields = {**ticket_fields, "category": category, "priority": priority}
        ticket = tickets.create(TicketCreate(conversation_id=conversation.id, **fields))
        ticket.created_at = baseline + timedelta(days=day)
        tickets.update_status(ticket.id, status)
        return ticket

    repair = TicketCategory.REPAIR
    high = TicketPriority.HIGH
    new = TicketStatus.NEW
    newest = create_ticket(repair, high, new, day=3)
    first = create_ticket(repair, high, new, day=1)
    second = create_ticket(repair, high, new, day=1)
    other_category = create_ticket(TicketCategory.OTHER, high, new, day=5)
    other_priority = create_ticket(repair, TicketPriority.LOW, new, day=5)
    other_status = create_ticket(repair, high, TicketStatus.CANCELLED, day=5)

    assert tickets.list() == [other_status, other_priority, other_category, newest, second, first]
    assert other_status not in tickets.list(status=new)
    assert other_category not in tickets.list(category=repair)
    assert other_priority not in tickets.list(priority=high)
    assert tickets.list(status=new, category=repair, priority=high, limit=2, offset=1) == [
        second, first
    ]
    assert tickets.list(offset=6) == []


@pytest.mark.parametrize("limit,offset", [(0, 0), (10, -1)])
def test_ticket_list_rejects_invalid_pagination(data_session: Session, limit: int, offset: int) -> None:
    with pytest.raises(ValueError):
        TicketRepository(data_session).list(limit=limit, offset=offset)


def test_conversation_draft_updates_keep_existing_fields(data_session: Session) -> None:
    conversations = ConversationRepository(data_session)
    conversation = conversations.create()
    other_conversation = conversations.create()
    assert UUID(conversation.id).version == 4
    assert conversations.get_by_id(conversation.id) is conversation
    assert conversation.state is ConversationState.COLLECTING
    assert conversation.draft_data == {}

    conversations.update_draft(conversation.id, TicketDraft(device=" Ноутбук ", priority="high"))
    conversations.update_draft(conversation.id, TicketDraft(description=None))
    data_session.refresh(conversation)

    assert conversation.draft_data == {"device": "Ноутбук", "priority": "high", "description": None}
    assert other_conversation.draft_data == {}
    assert ConversationRead.model_validate(conversation).draft_data.customer_name is None

    conversations.update_state(conversation.id, ConversationState.COMPLETED)
    data_session.refresh(conversation)
    assert conversation.state is ConversationState.COMPLETED
    assert conversations.get_by_id(str(uuid4())) is None


def test_draft_updates_preserve_other_sessions_changes(data_session: Session) -> None:
    conversations = ConversationRepository(data_session)
    conversation_id = conversations.create().id
    data_session.commit()

    with Session(data_session.get_bind()) as second_session:
        second = ConversationRepository(second_session)
        stale = second.get_by_id(conversation_id)
        assert stale is not None
        assert stale.draft_data == {}

        conversations.update_draft(conversation_id, TicketDraft(device="Ноутбук"))
        data_session.commit()

        saved = second.update_draft(conversation_id, TicketDraft(category="repair"))
        assert saved is stale
        assert saved.draft_data == {"device": "Ноутбук", "category": "repair"}
        second_session.commit()

    persisted = conversations.get_by_id(conversation_id)
    assert persisted is not None
    assert persisted.draft_data == {"device": "Ноутбук", "category": "repair"}


def test_messages_use_timestamp_then_id_in_history(data_session: Session) -> None:
    conversations = ConversationRepository(data_session)
    conversation = conversations.create()
    first_time = datetime(2026, 1, 1, tzinfo=UTC)
    later = conversations.add_message(conversation.id, MessageCreate(role="user", content="Вопрос"))
    earlier = conversations.add_message(
        conversation.id, MessageCreate(role="assistant", content=" Ответ ")
    )
    same_time = conversations.add_message(conversation.id, MessageCreate(role="user", content="Уточнение"))
    other = conversations.create()
    conversations.add_message(other.id, MessageCreate(role="assistant", content="Другой диалог"))
    later.created_at = first_time + timedelta(minutes=1)
    earlier.created_at = same_time.created_at = first_time

    history = conversations.list_messages(conversation.id)
    assert history == [earlier, same_time, later]
    assert conversation.messages == history
    assert MessageRead.model_validate(earlier).content == "Ответ"


def test_create_and_read_user(data_session: Session) -> None:
    users = UserRepository(data_session)
    user = users.create(username="operator", password_hash="test-hash")
    user_id = user.id
    data_session.expire_all()

    saved = users.get_by_id(user_id)
    assert saved is not None
    assert users.get_by_username("operator") is saved
    assert saved.password_hash == "test-hash"
    assert saved.created_at.tzinfo is UTC
    assert users.get_by_username("missing") is None


def test_committed_records_survive_reconnection(
    data_session: Session, test_settings: Settings, ticket_fields: dict[str, str]
) -> None:
    conversations = ConversationRepository(data_session)
    conversation_id = conversations.create().id
    conversations.update_draft(conversation_id, TicketDraft(device="Ноутбук"))
    message_id = conversations.add_message(
        conversation_id, MessageCreate(role="user", content="Тест")
    ).id
    ticket_id = TicketRepository(data_session).create(
        TicketCreate(conversation_id=conversation_id, **ticket_fields)
    ).id
    user_id = UserRepository(data_session).create(username="operator", password_hash="test-hash").id
    data_session.commit()
    data_session.close()

    engine, session_factory = create_database(test_settings.database_url)
    try:
        with session_factory() as session:
            saved_conversations = ConversationRepository(session)
            saved = saved_conversations.get_by_id(conversation_id)
            assert saved is not None
            assert saved.draft_data == {"device": "Ноутбук"}
            assert [message.id for message in saved_conversations.list_messages(conversation_id)] == [
                message_id
            ]
            assert TicketRepository(session).get_by_conversation_id(conversation_id).id == ticket_id
            assert UserRepository(session).get_by_id(user_id).username == "operator"
    finally:
        engine.dispose()


def test_repositories_participate_in_caller_rollback(
    data_session: Session, ticket_fields: dict[str, str]
) -> None:
    conversations = ConversationRepository(data_session)
    tickets = TicketRepository(data_session)
    users = UserRepository(data_session)

    conversation_id = conversations.create().id
    conversations.update_draft(conversation_id, TicketDraft(device="Ноутбук"))
    conversations.add_message(conversation_id, MessageCreate(role="user", content="Тест"))
    ticket_id = tickets.create(TicketCreate(conversation_id=conversation_id, **ticket_fields)).id
    user_id = users.create(username="operator", password_hash="test-hash").id

    data_session.rollback()

    assert conversations.get_by_id(conversation_id) is None
    assert conversations.list_messages(conversation_id) == []
    assert tickets.get_by_id(ticket_id) is None
    assert users.get_by_id(user_id) is None
