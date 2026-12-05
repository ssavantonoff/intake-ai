from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol, Self, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from app.models.enums import MessageRole, TicketCategory, TicketPriority
from app.schemas.ticket import CustomerName, Device, Phone, TicketDraft

WithdrawalField = Literal["customer_name", "phone", "device", "description", "category"]
WITHDRAWAL_FIELDS = get_args(WithdrawalField)

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
PHONE_CORRECTION_FIELDS = {"quote": TypeAdapter(Quote), "value": TypeAdapter(Phone)}
CORRECTION_FLAG = TypeAdapter(bool)
CATEGORY_VALUE = TypeAdapter(TicketCategory)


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
    withdrawals: dict[WithdrawalField, Quote] = Field(default_factory=dict)
    _phone_correction_pending: bool = PrivateAttr(default=False)
    _device_evidence: Evidence | None = PrivateAttr(default=None)
    _uncited_category: TicketCategory | None = PrivateAttr(default=None)

    @property
    def uncited_category(self) -> TicketCategory | None:
        return self._uncited_category

    @property
    def phone_correction_pending(self) -> bool:
        return self._phone_correction_pending

    @property
    def device_evidence(self) -> Evidence | None:
        return self._device_evidence

    @classmethod
    def from_model_output(cls, data: object) -> Self:
        try:
            return cls.model_validate(data)
        except ValidationError as error:
            if not isinstance(data, dict):
                raise
            optional_fields = cls.model_fields.keys() - {"topic"}
            invalid = set()
            for issue in error.errors(include_input=False, include_url=False):
                location = issue["loc"]
                if not location or location[0] not in optional_fields:
                    raise
                invalid.add(location[0])

        extraction = cls.model_validate({key: value for key, value in data.items() if key not in invalid})
        phone = data.get("phone")
        if "phone" in invalid and isinstance(phone, dict) and _is_correction(phone):
            extraction._phone_correction_pending = True

        category = data.get("category")
        if (
            "category" in invalid and isinstance(category, dict)
            and category.keys() <= {"value", "quote", "correction"} and _blank(category.get("quote"))
        ):
            try:
                CORRECTION_FLAG.validate_python(category.get("correction", False))
                extraction._uncited_category = CATEGORY_VALUE.validate_python(category.get("value"))
            except ValidationError:
                # A suggestion without a valid enum stays absent.
                pass

        device = data.get("device")
        if (
            "device" in invalid and isinstance(device, dict)
            and device.keys() <= {"value", "quote", "correction"} and _blank(device.get("value"))
        ):
            try:
                extraction._device_evidence = Evidence.model_validate({
                    key: value for key, value in device.items() if key != "value"
                })
            except ValidationError:
                # The invalid device stays absent if even its evidence is invalid.
                pass
        return extraction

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
                try:
                    for key in text_keys - blank_keys:
                        PHONE_CORRECTION_FIELDS[key].validate_python(entry[key])
                except ValidationError:
                    # Let the normal validator report this error under the phone field.
                    continue
                # Preserve the correction intent without treating either part as evidence.
                del normalized[field]
                phone_correction_pending = True

        extraction = handler(normalized)
        extraction._phone_correction_pending = phone_correction_pending
        return extraction


def _is_correction(entry: dict) -> bool:
    try:
        return CORRECTION_FLAG.validate_python(entry.get("correction", False))
    except ValidationError:
        return False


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
