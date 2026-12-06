from datetime import datetime
from typing import Annotated

from pydantic import UUID4, BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import TicketCategory, TicketPriority, TicketStatus

CustomerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Device = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


class TicketDraft(BaseModel):
    customer_name: CustomerName | None = None
    phone: Phone | None = None
    device: Device | None = None
    description: Description | None = None
    category: TicketCategory | None = None
    priority: TicketPriority | None = None


class TicketCreate(BaseModel):
    conversation_id: UUID4
    customer_name: CustomerName
    phone: Phone
    device: Device
    description: Description
    category: TicketCategory
    priority: TicketPriority = TicketPriority.UNSPECIFIED


class TicketRead(TicketCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: TicketStatus
    created_at: datetime
    updated_at: datetime


class TicketStatusUpdate(BaseModel):
    status: TicketStatus


class TicketListQuery(BaseModel):
    status: TicketStatus | None = None
    category: TicketCategory | None = None
    priority: TicketPriority | None = None
    search: str | None = None
    search_in_description: bool = True
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


class TicketPage(BaseModel):
    items: list[TicketRead]
    total: int
    limit: int
    offset: int
