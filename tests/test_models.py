import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, Settings
from app.database import Base, create_database
from app.models import Conversation, Ticket
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.repositories.users import UserRepository
from app.schemas.chat import MessageCreate
from app.schemas.ticket import TicketCreate


def test_init_command_creates_tables_and_preserves_data(test_settings: Settings) -> None:
    command = [sys.executable, "-m", "app.init_db"]
    environment = {**os.environ, "DATABASE_URL": test_settings.database_url}
    subprocess.run(command, cwd=PROJECT_ROOT, env=environment, check=True, timeout=15)

    engine, session_factory = create_database(test_settings.database_url)
    try:
        schema = inspect(engine)
        assert set(schema.get_table_names()) == {
            "conversations", "messages", "tickets", "users", "staff_sessions", "client_chat_sessions"
        }
        assert {index["name"] for index in schema.get_indexes("tickets")} == {
            "ix_tickets_status_created_id", "ix_tickets_created_id"
        }
        assert schema.get_indexes("messages")[0]["column_names"] == [
            "conversation_id", "created_at", "id"
        ]

        with session_factory.begin() as session:
            UserRepository(session).create(username="operator", password_hash="test-hash")

        subprocess.run(command, cwd=PROJECT_ROOT, env=environment, check=True, timeout=15)

        with session_factory() as session:
            user = UserRepository(session).get_by_username("operator")
            assert user is not None
            assert user.password_hash == "test-hash"
    finally:
        engine.dispose()


def test_init_adds_sessions_to_existing_database_without_losing_tickets(
    test_settings: Settings, ticket_fields: dict[str, str]
) -> None:
    engine, session_factory = create_database(test_settings.database_url)
    try:
        existing_names = {"conversations", "messages", "tickets", "users"}
        Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in existing_names])
        assert set(inspect(engine).get_table_names()) == existing_names
        with session_factory.begin() as session:
            conversation_id = ConversationRepository(session).create().id
            data = TicketCreate(conversation_id=conversation_id, **ticket_fields)
            ticket_id = TicketRepository(session).create(data).id

        command = [sys.executable, "-m", "app.init_db"]
        environment = {**os.environ, "DATABASE_URL": test_settings.database_url}
        for _ in range(2):
            subprocess.run(command, cwd=PROJECT_ROOT, env=environment, check=True, timeout=15)

        assert set(inspect(engine).get_table_names()) == existing_names | {"staff_sessions", "client_chat_sessions"}
        with session_factory() as session:
            ticket = TicketRepository(session).get_by_id(ticket_id)
            assert ticket is not None
            assert ticket.conversation_id == conversation_id
            assert ticket.description == ticket_fields["description"]
    finally:
        engine.dispose()


def test_ticket_conversation_id_is_unique(
    data_session: Session, ticket_fields: dict[str, str]
) -> None:
    conversation = ConversationRepository(data_session).create()
    tickets = TicketRepository(data_session)
    ticket_data = TicketCreate(conversation_id=conversation.id, **ticket_fields)
    tickets.create(ticket_data)

    with pytest.raises(IntegrityError, match=r"UNIQUE constraint failed: tickets.conversation_id"):
        tickets.create(ticket_data)


@pytest.mark.parametrize("record", ["ticket", "message"])
def test_foreign_keys_reject_unknown_conversations(
    data_session: Session, ticket_fields: dict[str, str], record: str
) -> None:
    unknown_id = str(uuid4())
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        if record == "ticket":
            TicketRepository(data_session).create(
                TicketCreate(conversation_id=unknown_id, **ticket_fields)
            )
        else:
            ConversationRepository(data_session).add_message(
                unknown_id, MessageCreate(role="user", content="Тест")
            )


@pytest.mark.parametrize(
    ("table", "column", "constraint"),
    [
        ("tickets", "category", "ticket_category"),
        ("tickets", "priority", "ticket_priority"),
        ("tickets", "status", "ticket_status"),
        ("conversations", "state", "conversation_state"),
        ("messages", "role", "message_role"),
    ],
)
def test_database_rejects_invalid_enum_values(
    data_session: Session,
    ticket_fields: dict[str, str],
    table: str,
    column: str,
    constraint: str,
) -> None:
    conversations = ConversationRepository(data_session)
    conversation = conversations.create()
    TicketRepository(data_session).create(TicketCreate(conversation_id=conversation.id, **ticket_fields))
    conversations.add_message(conversation.id, MessageCreate(role="assistant", content="Тест"))

    with pytest.raises(IntegrityError, match=f"CHECK constraint failed: {constraint}"):
        data_session.execute(text(f"UPDATE {table} SET {column} = :value"), {"value": "invalid"})


def test_username_is_unique(data_session: Session) -> None:
    users = UserRepository(data_session)
    users.create(username="operator", password_hash="test-hash")

    with pytest.raises(IntegrityError, match=r"UNIQUE constraint failed: users.username"):
        users.create(username="operator", password_hash="another-test-hash")


def test_timestamps_are_normalized_to_utc(data_session: Session) -> None:
    local_time = datetime(2026, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=3)))
    conversation = Conversation(created_at=local_time)
    data_session.add(conversation)
    data_session.flush()
    assert conversation.updated_at.tzinfo is UTC

    stored = data_session.scalar(text("SELECT created_at FROM conversations"))
    assert datetime.fromisoformat(stored) == datetime(2026, 1, 1, 9, 0)
    data_session.refresh(conversation)
    assert conversation.created_at.hour == 9
    assert conversation.created_at.tzinfo is UTC


def test_orm_persists_in_place_draft_changes(data_session: Session) -> None:
    conversation = ConversationRepository(data_session).create()
    conversation.draft_data["device"] = "Ноутбук"
    data_session.flush()
    data_session.refresh(conversation)

    assert conversation.draft_data == {"device": "Ноутбук"}


def test_ticket_model_applies_defaults(data_session: Session, ticket_fields: dict[str, str]) -> None:
    conversation = ConversationRepository(data_session).create()
    ticket = Ticket(conversation_id=conversation.id, **ticket_fields)
    data_session.add(ticket)
    data_session.flush()

    assert ticket.priority == "unspecified"
    assert ticket.status == "new"
    assert ticket.created_at.tzinfo is UTC
    assert ticket.updated_at.tzinfo is UTC
    stored = data_session.execute(text("SELECT category, priority, status FROM tickets")).one()
    assert tuple(stored) == ("diagnostics", "unspecified", "new")
