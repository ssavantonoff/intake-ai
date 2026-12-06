from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.orm import Session

from app.models.enums import TicketStatus
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.routers.auth import CSRF_HEADER
from app.schemas.ticket import TicketCreate
from app.services.tickets import InvalidStatusTransition, TicketService

pytestmark = pytest.mark.anyio


def create_ticket(session: Session, fields: dict[str, str], status: str = "new") -> int:
    conversation = ConversationRepository(session).create()
    repository = TicketRepository(session)
    ticket = repository.create(TicketCreate(conversation_id=conversation.id, **fields))
    repository.update_status(ticket.id, TicketStatus(status))
    return ticket.id


@pytest.fixture
def ticket_id(application: FastAPI, ticket_fields: dict[str, str]) -> int:
    with application.state.session_factory.begin() as session:
        return create_ticket(session, ticket_fields)


@pytest.fixture
def ticket_records(application: FastAPI, ticket_fields: dict[str, str]) -> dict[str, int]:
    with application.state.session_factory.begin() as session:
        repository = TicketRepository(session)
        sample = {
            **ticket_fields,
            "customer_name": "Тест СергеЁв",
            "phone": "000-0042",
            "device": "Планшет СЕВЕР",
            "description": "Яркость 100% на экране_2",
            "priority": "high",
        }
        matches = create_ticket(session, sample)
        same_time = create_ticket(session, {**ticket_fields, "priority": "high"})
        newest = create_ticket(session, {**ticket_fields, "category": "repair"}, status="in_progress")
        baseline = datetime(2026, 1, 1, tzinfo=UTC)
        repository.get_by_id(matches).created_at = baseline
        repository.get_by_id(same_time).created_at = baseline
        repository.get_by_id(newest).created_at = baseline + timedelta(days=1)
        return {"match": matches, "same_time": same_time, "newest": newest}


async def test_ticket_routes_require_employee_even_with_anonymous_session(
    client: AsyncClient, login_csrf: str, ticket_id: int
) -> None:
    assert (await client.get("/api/tickets")).status_code == 401
    assert (await client.get("/api/tickets/summary")).status_code == 401
    assert (await client.get(f"/api/tickets/{ticket_id}")).status_code == 401
    changed = await client.patch(
        f"/api/tickets/{ticket_id}/status", json={"status": "in_progress"},
        headers={CSRF_HEADER: login_csrf},
    )
    assert changed.status_code == 401


async def test_ticket_list_and_details_return_only_ticket_fields(
    client: AsyncClient, employee_csrf: str, ticket_records: dict[str, int]
) -> None:
    result = await client.get("/api/tickets")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    data = result.json()
    assert [item["id"] for item in data["items"]] == [
        ticket_records["newest"], ticket_records["same_time"], ticket_records["match"]
    ]
    assert (data["total"], data["limit"], data["offset"]) == (3, 20, 0)

    detail = await client.get(f"/api/tickets/{ticket_records['match']}")
    assert detail.status_code == 200
    assert detail.json() == data["items"][2]
    assert set(detail.json()) == {
        "id", "conversation_id", "customer_name", "phone", "device", "description",
        "category", "priority", "status", "created_at", "updated_at"
    }
    assert employee_csrf not in result.text


async def test_ticket_filters_and_pagination_preserve_filtered_total(
    client: AsyncClient, employee_csrf: str, ticket_records: dict[str, int]
) -> None:
    for filters, expected in (
        ({"status": "in_progress"}, [ticket_records["newest"]]),
        ({"category": "repair"}, [ticket_records["newest"]]),
        ({"priority": "high"}, [ticket_records["same_time"], ticket_records["match"]]),
    ):
        result = await client.get("/api/tickets", params=filters)
        assert result.status_code == 200
        assert result.json()["total"] == len(expected)
        assert [item["id"] for item in result.json()["items"]] == expected

    filters = {"status": "new", "category": "diagnostics", "priority": "high", "limit": 1}
    page = await client.get("/api/tickets", params={**filters, "offset": 1})
    assert page.status_code == 200
    assert (page.json()["total"], page.json()["limit"], page.json()["offset"]) == (2, 1, 1)
    assert [item["id"] for item in page.json()["items"]] == [ticket_records["match"]]
    beyond = await client.get("/api/tickets", params={**filters, "offset": 2})
    assert beyond.json() == {"items": [], "total": 2, "limit": 1, "offset": 2}


async def test_ticket_search_supports_cyrillic_and_literal_symbols(
    client: AsyncClient, employee_csrf: str, ticket_records: dict[str, int]
) -> None:
    for term in ("СЕРГЕёВ", "000-0042", "планшет север", "яРкОсТь", "%", "_"):
        result = await client.get("/api/tickets", params={"search": term})
        assert result.status_code == 200
        assert [item["id"] for item in result.json()["items"]] == [ticket_records["match"]], term

    missing = await client.get("/api/tickets", params={"search": "ничего"})
    assert missing.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


async def test_staff_search_limits_matching_to_client_and_device(
    client: AsyncClient, employee_csrf: str, ticket_records: dict[str, int],
) -> None:
    filters = {"search_in_description": "false", "status": "new", "category": "diagnostics", "priority": "high"}
    for term in ("СЕРГЕёВ", "000-0042", "планшет север"):
        page = await client.get("/api/tickets", params={**filters, "search": term, "limit": 1})
        assert page.status_code == 200 and page.json()["total"] == 1
        assert [item["id"] for item in page.json()["items"]] == [ticket_records["match"]]
    description_only = await client.get("/api/tickets", params={**filters, "search": "яркость"})
    assert description_only.json()["total"] == 0


async def test_summary_is_global_and_reflects_a_status_change(
    client: AsyncClient, employee_csrf: str, ticket_records: dict[str, int],
) -> None:
    summary = await client.get("/api/tickets/summary")
    assert summary.status_code == 200 and summary.headers["cache-control"] == "no-store"
    assert summary.json() == {"new": 2, "in_progress": 1, "completed": 0, "cancelled": 0}

    page = await client.get("/api/tickets", params={"status": "in_progress", "limit": 1})
    assert page.json()["total"] == 1
    updated = await client.patch(
        f"/api/tickets/{ticket_records['newest']}/status",
        headers={CSRF_HEADER: employee_csrf}, json={"status": "completed"},
    )
    assert updated.status_code == 200
    assert (await client.get("/api/tickets/summary")).json() == {
        "new": 2, "in_progress": 0, "completed": 1, "cancelled": 0,
    }


@pytest.mark.parametrize("params", [{"limit": 101}, {"limit": 0}, {"offset": -1}, {"status": "bad"}])
async def test_invalid_ticket_filters_return_422(
    client: AsyncClient, employee_csrf: str, params: dict[str, object]
) -> None:
    assert (await client.get("/api/tickets", params=params)).status_code == 422


async def test_ticket_update_requires_current_csrf(
    client: AsyncClient, employee_csrf: str, login_csrf: str, ticket_id: int
) -> None:
    url = f"/api/tickets/{ticket_id}/status"
    for headers in ({}, {CSRF_HEADER: login_csrf}):
        result = await client.patch(url, json={"status": "in_progress"}, headers=headers)
        assert result.status_code == 403
    assert (await client.get(f"/api/tickets/{ticket_id}")).json()["status"] == "new"


@pytest.mark.parametrize(
    ("initial", "target", "expected"),
    [
        ("new", "in_progress", 200), ("new", "cancelled", 200),
        ("in_progress", "completed", 200), ("in_progress", "cancelled", 200),
        ("new", "completed", 409), ("in_progress", "new", 409),
        ("completed", "cancelled", 409), ("cancelled", "in_progress", 409),
        ("completed", "completed", 200), ("cancelled", "cancelled", 200),
    ],
)
async def test_ticket_status_transitions(
    client: AsyncClient, employee_csrf: str, application: FastAPI, ticket_fields: dict[str, str],
    initial: str, target: str, expected: int,
) -> None:
    with application.state.session_factory.begin() as session:
        ticket_id = create_ticket(session, ticket_fields, status=initial)
        before = datetime(2026, 1, 1, tzinfo=UTC)
        TicketRepository(session).get_by_id(ticket_id).updated_at = before

    response = await client.patch(
        f"/api/tickets/{ticket_id}/status", json={"status": target}, headers={CSRF_HEADER: employee_csrf}
    )
    assert response.status_code == expected

    with application.state.session_factory() as session:
        ticket = TicketRepository(session).get_by_id(ticket_id)
        assert ticket is not None
        assert ticket.status == (target if expected == 200 else initial)
        if expected == 200 and initial != target:
            assert ticket.updated_at > before
        else:
            assert ticket.updated_at == before


async def test_missing_ticket_returns_404(client: AsyncClient, employee_csrf: str) -> None:
    detail = await client.get("/api/tickets/1234")
    status = await client.patch(
        "/api/tickets/1234/status", json={"status": "cancelled"}, headers={CSRF_HEADER: employee_csrf}
    )
    assert detail.status_code == status.status_code == 404


def test_status_transition_rechecks_after_a_concurrent_write(
    data_session: Session, ticket_fields: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket_id = create_ticket(data_session, ticket_fields)
    data_session.commit()
    first_service = TicketService(data_session)
    compare_and_set = first_service.tickets.compare_and_set_status

    def interleave(ticket_id: int, expected: TicketStatus, new_status: TicketStatus) -> bool:
        with Session(data_session.get_bind()) as second, second.begin():
            TicketService(second).change_status(ticket_id, TicketStatus.CANCELLED)
        return compare_and_set(ticket_id, expected, new_status)

    monkeypatch.setattr(first_service.tickets, "compare_and_set_status", interleave)
    with pytest.raises(InvalidStatusTransition):
        first_service.change_status(ticket_id, TicketStatus.IN_PROGRESS)
    data_session.rollback()

    assert first_service.get(ticket_id, refresh=True).status is TicketStatus.CANCELLED
