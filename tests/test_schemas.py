from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.chat import MessageCreate
from app.schemas.ticket import TicketCreate, TicketDraft, TicketStatusUpdate


def test_ticket_schema_strips_whitespace_and_accepts_phone_as_text(
    ticket_fields: dict[str, str],
) -> None:
    data = {field: f"  {value}  " for field, value in ticket_fields.items() if field != "category"}
    data["phone"] = " доп. номер "
    ticket = TicketCreate(conversation_id=uuid4(), category="diagnostics", **data)

    assert ticket.customer_name == ticket_fields["customer_name"]
    assert ticket.phone == "доп. номер"
    assert ticket.device == ticket_fields["device"]
    assert ticket.description == ticket_fields["description"]


def test_ticket_schema_rejects_missing_required_field(ticket_fields: dict[str, str]) -> None:
    data = {"conversation_id": uuid4(), **ticket_fields}
    del data["category"]

    with pytest.raises(ValidationError, match="category"):
        TicketCreate.model_validate(data)


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("conversation_id", "bad-uuid"),
        ("customer_name", " " * 3),
        ("customer_name", "а" * 101),
        ("phone", 100),
        ("phone", " " * 3),
        ("phone", "1" * 33),
        ("device", "д" * 201),
        ("description", "д" * 5001),
        ("category", "invalid"),
        ("priority", "invalid"),
    ],
)
def test_ticket_schema_rejects_invalid_fields(
    ticket_fields: dict[str, str], field: str, invalid: object
) -> None:
    data = {"conversation_id": uuid4(), **ticket_fields, field: invalid}

    with pytest.raises(ValidationError, match=field):
        TicketCreate.model_validate(data)


def test_draft_schema_distinguishes_omitted_fields_from_null() -> None:
    draft = TicketDraft(phone=None, device=" Ноутбук ")

    assert draft.model_dump(mode="json", exclude_unset=True) == {"phone": None, "device": "Ноутбук"}
    assert TicketDraft().model_dump(exclude_unset=True) == {}


def test_ticket_status_schema_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError, match="status"):
        TicketStatusUpdate(status="invalid")


@pytest.mark.parametrize(("role", "content"), [("system", "Тест"), ("user", "   "), ("user", "д" * 4001)])
def test_message_schema_rejects_invalid_content_or_role(role: str, content: str) -> None:
    with pytest.raises(ValidationError):
        MessageCreate(role=role, content=content)
