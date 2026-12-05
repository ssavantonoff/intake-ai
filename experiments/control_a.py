"""Stage 4.1 validation retained for reproducing the original A results."""

from app.ai.provider import Extraction
from app.models.enums import TicketPriority
from app.services.chat import Snapshot
from app.services.device_names import device_from_quote, quoted_device
from app.services.phone import mentions_phone_correction, normalize_phone, phone_is_quoted
from app.services.urgency import read_priority


def merge_extraction(
    snapshot: Snapshot, message: str, extraction: Extraction
) -> tuple[dict[str, str], bool]:
    draft = snapshot.draft
    changes: dict[str, str] = {}
    name = extraction.customer_name
    if name and name.quote in message and name.value.casefold() in name.quote.casefold() and (
        draft.customer_name is None or name.correction
    ):
        changes["customer_name"] = name.value

    device = extraction.device
    if device and device.quote in message and (draft.device is None or device.correction):
        wording = quoted_device(device.value, device.quote)
        if wording is not None:
            changes["device"] = wording
    evidence = extraction.device_evidence
    if evidence and (draft.device is None or evidence.correction):
        wording = device_from_quote(evidence.quote, message)
        if wording is not None:
            changes["device"] = wording

    phone = extraction.phone
    correction_requested = extraction.phone_correction_pending or mentions_phone_correction(message) or bool(
        phone and phone.correction
    )
    needs_phone = snapshot.phone_needs_correction or correction_requested
    if phone and (draft.phone is None or needs_phone or phone.correction):
        canonical = normalize_phone(phone.value)
        quote_present = phone.quote in message
        repeats_old = correction_requested and canonical == draft.phone and normalize_phone(message) != canonical
        if canonical and quote_present and phone_is_quoted(canonical, phone.quote) and not repeats_old:
            changes["phone"] = canonical
            needs_phone = False
        elif phone.correction or quote_present:
            needs_phone = True

    description = extraction.description
    if description and description.quote in message:
        if not draft.description or description.correction:
            changes["description"] = description.quote
        elif description.quote.casefold() not in draft.description.casefold():
            combined = f"{draft.description}\n{description.quote}"
            if len(combined) <= 5000:
                changes["description"] = combined

    category = extraction.category
    if category and (
        category.quote in message or category.quote in (draft.description or "")
    ) and (draft.category is None or (category.correction and category.quote in message)):
        changes["category"] = category.value

    stated_priority = read_priority(message)
    if stated_priority.value is not None:
        changes["priority"] = stated_priority.value
    elif not stated_priority.ambiguous:
        priority = extraction.priority
        if priority and priority.quote in message and (
            draft.priority in (None, TicketPriority.UNSPECIFIED) or priority.correction
        ):
            changes["priority"] = priority.value

    return changes, needs_phone
