from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.models.enums import TicketStatus
from app.routers.auth import Database, require_employee, require_employee_csrf
from app.schemas.ticket import TicketListQuery, TicketPage, TicketRead, TicketStatusUpdate
from app.services.tickets import InvalidStatusTransition, TicketNotFound, TicketService

router = APIRouter(prefix="/tickets", dependencies=[Depends(require_employee)])
TicketId = Annotated[int, Path(ge=1, le=2**63 - 1)]
TICKET_NOT_FOUND = "Заявка не найдена."


@router.get("")
def list_tickets(query: Annotated[TicketListQuery, Query()], database: Database) -> TicketPage:
    return TicketService(database).list(query)


@router.get("/summary")
def ticket_summary(database: Database) -> dict[TicketStatus, int]:
    return TicketService(database).summary()


@router.get("/{ticket_id}")
def read_ticket(ticket_id: TicketId, database: Database) -> TicketRead:
    try:
        ticket = TicketService(database).get(ticket_id)
    except TicketNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, TICKET_NOT_FOUND) from None
    return TicketRead.model_validate(ticket)


@router.patch("/{ticket_id}/status", dependencies=[Depends(require_employee_csrf)])
def change_ticket_status(ticket_id: TicketId, data: TicketStatusUpdate, database: Database) -> TicketRead:
    try:
        ticket = TicketService(database).change_status(ticket_id, data.status)
    except TicketNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, TICKET_NOT_FOUND) from None
    except InvalidStatusTransition:
        raise HTTPException(status.HTTP_409_CONFLICT, "Недопустимый переход статуса.") from None

    result = TicketRead.model_validate(ticket)
    database.commit()
    return result
