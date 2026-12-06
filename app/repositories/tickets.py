from __future__ import annotations

from sqlalchemy import Select, func, or_, select, true, update
from sqlalchemy.orm import Session, aliased

from app.models import Ticket
from app.models.enums import TicketCategory, TicketPriority, TicketStatus
from app.schemas.ticket import TicketCreate, TicketListQuery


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

    def get_by_id(self, ticket_id: int, *, refresh: bool = False) -> Ticket | None:
        return self.session.get(Ticket, ticket_id, populate_existing=refresh)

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

        query = self._filtered(status=status, category=category, priority=priority)
        query = query.order_by(Ticket.created_at.desc(), Ticket.id.desc())
        return list(self.session.scalars(query.limit(limit).offset(offset)))

    def page(self, query: TicketListQuery) -> tuple[list[Ticket], int]:
        filtered = self._filtered(
            status=query.status, category=query.category, priority=query.priority, search=query.search,
            search_in_description=query.search_in_description,
        ).cte()
        page = (
            select(filtered)
            .order_by(filtered.c.created_at.desc(), filtered.c.id.desc())
            .limit(query.limit)
            .offset(query.offset)
            .subquery()
        )
        totals = select(func.count().label("total")).select_from(filtered).subquery()
        ticket = aliased(Ticket, page)
        # Один запрос даёт согласованные результаты и total даже за пределами последней страницы.
        statement = (
            select(ticket, totals.c.total)
            .select_from(totals)
            .outerjoin(ticket, true())
            .order_by(ticket.created_at.desc(), ticket.id.desc())
        )
        rows = self.session.execute(statement).all()
        return [item for item, _ in rows if item is not None], rows[0].total

    def count_by_status(self) -> dict[TicketStatus, int]:
        statement = select(Ticket.status, func.count()).group_by(Ticket.status)
        return {status: count for status, count in self.session.execute(statement)}

    def _filtered(
        self,
        *,
        status: TicketStatus | None,
        category: TicketCategory | None,
        priority: TicketPriority | None,
        search: str | None = None,
        search_in_description: bool = True,
    ) -> Select[tuple[Ticket]]:
        query = select(Ticket)
        if status is not None:
            query = query.where(Ticket.status == status)
        if category is not None:
            query = query.where(Ticket.category == category)
        if priority is not None:
            query = query.where(Ticket.priority == priority)
        if search:
            term = search.casefold()
            columns = [Ticket.customer_name, Ticket.phone, Ticket.device]
            if search_in_description:
                columns.append(Ticket.description)
            matches = (func.instr(func.unicode_casefold(column), term) > 0 for column in columns)
            query = query.where(or_(*matches))
        return query

    def compare_and_set_status(
        self, ticket_id: int, expected: TicketStatus, new_status: TicketStatus
    ) -> bool:
        result = self.session.execute(
            update(Ticket)
            .where(Ticket.id == ticket_id, Ticket.status == expected)
            .values(status=new_status)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    def update_status(self, ticket_id: int, status: TicketStatus) -> Ticket | None:
        ticket = self.get_by_id(ticket_id)
        if ticket is not None:
            ticket.status = status
            self.session.flush()
        return ticket
