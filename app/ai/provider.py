from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.enums import MessageRole, TicketCategory, TicketPriority
from app.schemas.ticket import CustomerName, Device, Phone, TicketDraft

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: Quote
    correction: bool = False


class ExtractedField[T](Evidence):
    value: T


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: Literal["service", "off_topic", "instruction"]
    customer_name: ExtractedField[CustomerName] | None = None
    phone: ExtractedField[Phone] | None = None
    device: ExtractedField[Device] | None = None
    description: Evidence | None = None
    category: ExtractedField[TicketCategory] | None = None
    priority: ExtractedField[TicketPriority] | None = None


@dataclass(frozen=True)
class ChatTurn:
    role: MessageRole
    content: str


class AIUnavailable(Exception):
    pass


class AITimeout(Exception):
    pass


class AIRequestRejected(Exception):
    pass


class AIInvalidResponse(Exception):
    pass


class AIProvider(Protocol):
    async def extract(
        self, message: str, *, history: Sequence[ChatTurn], draft: TicketDraft
    ) -> Extraction: ...
