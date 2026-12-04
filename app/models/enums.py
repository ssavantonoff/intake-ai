from enum import StrEnum

from sqlalchemy import Enum


class TicketCategory(StrEnum):
    REPAIR = "repair"
    DIAGNOSTICS = "diagnostics"
    MAINTENANCE = "maintenance"
    CONSULTATION = "consultation"
    OTHER = "other"


class TicketPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    UNSPECIFIED = "unspecified"


class TicketStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ConversationState(StrEnum):
    COLLECTING = "collecting"
    COMPLETED = "completed"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


def enum_column(enum_type: type[StrEnum], name: str) -> Enum:
    return Enum(
        enum_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )
