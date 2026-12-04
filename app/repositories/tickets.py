from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Ticket
from app.models.enums import TicketCategory, TicketPriority, TicketStatus
from app.schemas.ticket import TicketCreate


class TicketRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, data: TicketCreate) -> Ticket:
        ticket = Ticket(
            conversation_id=str(data.conversation_id),
            customer_name=data.customer_name,
            phone=data.phone,
            device=data.device,
            description=data.description,
            category=data.category,
            priority=data.priority,
        )
        self.session.add(ticket)
        self.session.flush()
        return ticket

    def get_by_id(self, ticket_id: int) -> Ticket | None:
        return self.session.get(Ticket, ticket_id)

    def get_by_conversation_id(self, conversation_id: str) -> Ticket | None:
        return self.session.scalar(select(Ticket).where(Ticket.conversation_id == conversation_id))

    def list(
        self,
        *,
        status: TicketStatus | None = None,
        category: TicketCategory | None = None,
        priority: TicketPriority | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Ticket]:
        if limit < 1 or offset < 0:
            raise ValueError("Лимит должен быть положительным, смещение — неотрицательным")

        query = select(Ticket)
        if status is not None:
            query = query.where(Ticket.status == status)
        if category is not None:
            query = query.where(Ticket.category == category)
        if priority is not None:
            query = query.where(Ticket.priority == priority)

        query = query.order_by(Ticket.created_at.desc(), Ticket.id.desc())
        return list(self.session.scalars(query.limit(limit).offset(offset)))

    def update_status(self, ticket_id: int, status: TicketStatus) -> Ticket | None:
        ticket = self.get_by_id(ticket_id)
        if ticket is not None:
            ticket.status = status
            self.session.flush()
        return ticket
