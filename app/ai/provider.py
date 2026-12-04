from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    ModelWrapValidatorHandler,
    PrivateAttr,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from app.models.enums import MessageRole, TicketCategory, TicketPriority
from app.schemas.ticket import CustomerName, Device, Phone, TicketDraft

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
PHONE_CORRECTION_FIELDS = {"quote": TypeAdapter(Quote), "value": TypeAdapter(Phone)}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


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
    _phone_correction_pending: bool = PrivateAttr(default=False)

    @property
    def phone_correction_pending(self) -> bool:
        return self._phone_correction_pending

    @model_validator(mode="wrap")
    @classmethod
    def normalize_empty_fields(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        if not isinstance(data, dict):
            return handler(data)

        normalized = data.copy()
        phone_correction_pending = False
        for field in cls.model_fields.keys() - {"topic"}:
            entry = data.get(field)
            text_keys = {"quote"} if field == "description" else {"quote", "value"}
            if not isinstance(entry, dict) or not entry.keys() <= text_keys | {"correction"}:
                continue

            blank_keys = {key for key in text_keys if _blank(entry.get(key))}
            correction = entry.get("correction", False)
            if correction is False and blank_keys == text_keys:
                del normalized[field]
            elif field == "phone" and correction is True and blank_keys:
                for key in text_keys - blank_keys:
                    PHONE_CORRECTION_FIELDS[key].validate_python(entry[key])
                # Preserve the correction intent without treating either part as evidence.
                del normalized[field]
                phone_correction_pending = True

        extraction = handler(normalized)
        extraction._phone_correction_pending = phone_correction_pending
        return extraction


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
