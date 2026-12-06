from sqlalchemy.orm import Session

from app.models import Ticket
from app.models.enums import TicketStatus
from app.repositories.tickets import TicketRepository
from app.schemas.ticket import TicketListQuery, TicketPage, TicketRead

ALLOWED_TRANSITIONS = {
    TicketStatus.NEW: {TicketStatus.IN_PROGRESS, TicketStatus.CANCELLED},
    TicketStatus.IN_PROGRESS: {TicketStatus.COMPLETED, TicketStatus.CANCELLED},
    TicketStatus.COMPLETED: set(),
    TicketStatus.CANCELLED: set(),
}


class TicketNotFound(Exception):
    pass


class InvalidStatusTransition(Exception):
    pass


class TicketService:
    def __init__(self, session: Session) -> None:
        self.tickets = TicketRepository(session)

    def list(self, query: TicketListQuery) -> TicketPage:
        items, total = self.tickets.page(query)
        return TicketPage(
            items=[TicketRead.model_validate(item) for item in items],
            total=total,
            limit=query.limit,
            offset=query.offset,
        )

    def get(self, ticket_id: int, *, refresh: bool = False) -> Ticket:
        ticket = self.tickets.get_by_id(ticket_id, refresh=refresh)
        if ticket is None:
            raise TicketNotFound
        return ticket

    def summary(self) -> dict[TicketStatus, int]:
        counts = self.tickets.count_by_status()
        return {status: counts.get(status, 0) for status in TicketStatus}

    def change_status(self, ticket_id: int, new_status: TicketStatus) -> Ticket:
        while True:
            ticket = self.get(ticket_id, refresh=True)
            current = ticket.status
            if new_status == current:
                return ticket
            if new_status not in ALLOWED_TRANSITIONS[current]:
                raise InvalidStatusTransition
            if self.tickets.compare_and_set_status(ticket_id, current, new_status):
                return self.get(ticket_id, refresh=True)
