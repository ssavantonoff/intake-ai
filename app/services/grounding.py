import re
from collections.abc import Sequence

from app.ai.provider import ChatTurn, Extraction
from app.models.enums import MessageRole, TicketPriority
from app.schemas.ticket import TicketDraft
from app.services.contact import CONTACT, read_contact
from app.services.device_names import (
    AFTER_AMBIGUITY, BEFORE_AMBIGUITY, DEVICE_ALIASES, DEVICE_TYPES, DEVICE_VALUE,
    DEVICE_WORD, device_from_quote, quoted_device,
)
from app.services.intake_evidence import (
    ACTION, CORRECTION, FIELD_WORDS, INTENTS, NAME_CLAIM, RETRACTION, WITHDRAWAL_COMMAND, requested_categories,
)
from app.services.phone import normalize_phone, phone_is_quoted
from app.services.source_text import SourceSpan, find_source, matches_in
from app.services.urgency import read_priority

REQUIRED = ("device", "description", "customer_name", "phone", "category")
QUESTION_VOICES = {
    "device": ("Какое устройство требует обслуживания?", "Напишите тип и модель устройства."),
    "description": ("Что произошло с устройством и как проявляется неисправность?",
                    "Опишите, что вы заметили и когда это началось."),
    "customer_name": ("Как к вам обращаться?", "Напишите имя для заявки."),
    "phone": ("Укажите контактный телефон, например +7 (900) 123-45-67.",
              "Укажите контактный телефон для связи. Можно написать только номер."),
    "category": ("С чем помочь: хотите разобраться в причине, узнать условия или заказать услугу?",
                 "Какой результат вы хотите получить от сервисного центра?"),
}
OFF_TOPIC = "Я могу помочь с заявкой в сервисный центр. Расскажите, с чем нужна помощь."
WAITING = "Когда будете готовы, пришлите недостающие данные одним сообщением."
PHONE_QUESTION = re.compile(r"(?:телефон|номер\s+для\s+связи)", re.I)
NAME_FOLLOWUP = re.compile(r"[А-ЯЁA-Z][а-яёa-z]+(?:[- ][А-ЯЁA-Z][а-яёa-z]+){0,2}[.!]?")
TYPED_DEVICES = DEVICE_TYPES | {"пк", "проектор", "сканер", "роутер", "мфу"}
CLAUSE_END = re.compile(r"[.!?;\n]")


def next_questions(missing: Sequence[str], history: Sequence[ChatTurn]) -> str:
    asked = [turn.content for turn in history if turn.role == MessageRole.ASSISTANT]
    questions = []
    for field in missing:
        for question in QUESTION_VOICES[field]:
            if not any(question in reply for reply in asked):
                questions.append(question)
                break
        if len(questions) == 2:
            break
    return " ".join(questions) or WAITING


def client_turns(history: Sequence[ChatTurn], message: str) -> tuple[list[str], list[str]]:
    sources, prompts = [], []
    preceding = ""
    for index, turn in enumerate(history):
        if turn.role == MessageRole.ASSISTANT:
            preceding = turn.content
        elif turn.role == MessageRole.USER:
            denied = index + 1 < len(history) and history[index + 1] == ChatTurn(MessageRole.ASSISTANT, OFF_TOPIC)
            if not denied:
                sources.append(turn.content)
                prompts.append(preceding)
            preceding = ""
    return [*sources, message], [*prompts, preceding]


def correction_fields(message: str, draft: TicketDraft, extraction: Extraction | None = None) -> set[str]:
    clauses = CLAUSE_END.split(message)
    targets = set()
    for clause in clauses:
        if not (CORRECTION.search(clause) or RETRACTION.search(clause)):
            continue
        scoped = {key for key, pattern in FIELD_WORDS.items() if pattern.search(clause)}
        if not scoped and not CONTACT.search(clause):
            for key in ("customer_name", "device"):
                if (old := getattr(draft, key)) and matches_in(clause, old):
                    scoped.add(key)
            if requested_categories(clause) or (draft.category and INTENTS[draft.category].search(clause)):
                scoped.add("category")
            # An explicit correction of a stated symptom can omit a field label.
            if not scoped and (old := draft.description) and any(
                matches_in(clause, part) for part in old.splitlines()
            ):
                scoped.add("description")
        targets.update(scoped)
    # A short correction can name the old value or explicitly negate the previous
    # description without using a field label.
    if not targets and draft.description and not (CONTACT.search(message) or ACTION.search(message)):
        if re.match(r"^\s*нет\s*[,.:]", message, re.I) and re.search(r"\b(?:точнее|на\s+самом\s+деле)\b", message, re.I):
            targets.add("description")
    if extraction:
        for key in ("customer_name", "device", "description", "category"):
            field = getattr(extraction, key) or (extraction.device_evidence if key == "device" else None)
            if field and field.correction and (CORRECTION.search(message) or RETRACTION.search(message)):
                targets.add(key)
    return targets


def is_withdrawn(span: SourceSpan, message: str) -> bool:
    before = message[:span.start]
    after = message[span.end:]
    return bool(
        re.search(r"\b(?:не|кроме|вместо|раньше|ранее|прежн(?:ий|яя|ее)|не\s+указывайте)\s+(?:(?:мой|моя|моё|этот)\s+)?$", before, re.I)
        or re.match(r"^\s*[,—:]?\s*(?:не\s+(?:мо[йяё]|актуальн\w*|верн\w*)|неверн\w*)\b", after, re.I)
        or WITHDRAWAL_COMMAND.search(CLAUSE_END.split(before)[-1])
    )


def device_value(value: str | None, span: SourceSpan, message: str) -> str | None:
    if is_withdrawn(span, message) or BEFORE_AMBIGUITY.search(message[:span.start]) or AFTER_AMBIGUITY.match(message[span.end:]):
        return None
    if value is None:
        return device_from_quote(span.text, message)
    part = quoted_device(value, span.text)
    if part is None:
        return None
    matches = matches_in(span.text, part)
    if len(matches) != 1:
        return None
    located = matches[0]
    start, end = span.start + located.start, span.start + located.end
    if (
        is_withdrawn(SourceSpan(span.turn, start, end, part), message)
        or BEFORE_AMBIGUITY.search(message[:start]) or AFTER_AMBIGUITY.match(message[end:])
    ):
        return None
    if full := device_from_quote(span.text, message):
        return full
    # Keep an adjacent type from the same confirmed quote, including when it also contains symptoms.
    preceding = list(DEVICE_WORD.finditer(span.text[:located.start]))
    for count in (2, 1):
        if len(preceding) < count:
            continue
        start = preceding[-count].start()
        words = span.text[start:located.start].split()
        if words != [item[0] for item in preceding[-count:]]:
            continue
        type_name = " ".join(words).casefold()
        type_name = DEVICE_ALIASES.get(type_name, type_name)
        if type_name not in TYPED_DEVICES:
            type_name = re.sub(r"(?:ом|[аеу])$", "", type_name)
        candidate = span.text[start:located.end]
        if type_name in TYPED_DEVICES and len(candidate) <= 200:
            original = SourceSpan(span.turn, span.start + start, span.start + located.end, candidate)
            if is_withdrawn(original, message) or BEFORE_AMBIGUITY.search(message[:original.start]):
                return None
            return DEVICE_VALUE.validate_python(candidate)
    return part


def _recover_name(
    sources: Sequence[str], prompts: Sequence[str], *, history_allowed: bool, old: str | None,
) -> str | None:
    candidates = []
    indices = range(len(sources) - 1, -1, -1) if history_allowed else (len(sources) - 1,)
    for index in indices:
        message = sources[index]
        claims = [match["name"] for match in NAME_CLAIM.finditer(message)]
        if not claims and any(question in prompts[index] for question in QUESTION_VOICES["customer_name"]):
            if NAME_FOLLOWUP.fullmatch(message.strip()):
                claims = [message.strip().rstrip(".!")]
        if len(claims) > 1:
            return None
        if claims:
            spans = matches_in(message, claims[0])
            if len(spans) != 1 or is_withdrawn(spans[0], message) or (old and claims[0].casefold() == old.casefold()):
                return None
            candidates.append(claims[0])
            if index == len(sources) - 1:
                return claims[0]
        if (CORRECTION.search(message) or RETRACTION.search(message)) and FIELD_WORDS["customer_name"].search(message):
            break
    return candidates[0] if len(set(candidates)) == 1 else None


def _ground_contact(
    draft: TicketDraft, pending: set[str], sources: Sequence[str], prompts: Sequence[str], extraction: Extraction,
) -> tuple[str | None, bool]:
    message = sources[-1]
    contact = read_contact(message, asked=bool(PHONE_QUESTION.search(prompts[-1])),
                           previous=draft.phone, pending="phone" in pending)
    field = extraction.phone
    model_correction = extraction.phone_correction_pending or bool(field and field.correction)
    if model_correction and field:
        span = find_source(field.quote, sources, history_allowed=False)
        canonical = normalize_phone(field.value)
        if not (span and canonical and phone_is_quoted(canonical, span.text) and canonical == contact.value):
            return None, True
    if contact.value and (not draft.phone or "phone" in pending or contact.correction or model_correction):
        return contact.value, False
    if contact.unresolved or model_correction or "phone" in pending:
        return None, True
    if not draft.phone:
        previous = [
            read_contact(source, asked=bool(PHONE_QUESTION.search(prompt)))
            for source, prompt in zip(sources[:-1], prompts[:-1], strict=True)
        ]
        for item in reversed(previous):
            if item.value:
                return item.value, False
            if item.unresolved:
                return None, True
    return None, False


def _superseded(key: str, source: str, later: str, draft: TicketDraft) -> bool:
    if key in correction_fields(later, draft):
        return True
    if key == "customer_name":
        return bool(NAME_CLAIM.search(later))
    if key == "category":
        intent = requested_categories(later)
        return bool(intent and intent != requested_categories(source))
    if key == "device":
        return bool(re.search(r"\b(?:устройство|модель|марка)\s*[:—]", later, re.I))
    return False


def merge_grounded(
    draft: TicketDraft, history: Sequence[ChatTurn], pending_fields: frozenset[str],
    message: str, extraction: Extraction,
) -> tuple[dict[str, str], frozenset[str]]:
    changes: dict[str, str] = {}
    pending = set(pending_fields)
    corrected = correction_fields(message, draft, extraction)
    pending.update(corrected)
    sources, prompts = client_turns(history, message)
    current_turn = len(sources) - 1

    phone, pending_phone = _ground_contact(draft, pending, sources, prompts, extraction)
    if phone:
        changes["phone"] = phone
    if pending_phone:
        pending.add("phone")
    else:
        pending.discard("phone")

    for key in ("customer_name", "device", "description", "category"):
        old = getattr(draft, key)
        field = getattr(extraction, key) or (extraction.device_evidence if key == "device" else None)
        if not field or (old and key not in pending and key != "description"):
            continue
        # Older client text can fill a gap, but never resolve a current withdrawal or replace saved data.
        span = find_source(field.quote, sources, history_allowed=not old and key not in pending)
        if not span:
            continue
        source = sources[span.turn]
        if span.turn != current_turn and any(
            _superseded(key, source, later, draft) for later in sources[span.turn + 1:]
        ):
            continue
        if key == "customer_name":
            names = matches_in(span.text, field.value)
            if len(names) != 1:
                continue
            name = names[0]
            literal = SourceSpan(span.turn, span.start + name.start, span.start + name.end, name.text)
            if is_withdrawn(literal, source) or len(name.text) > 100:
                continue
            value = name.text
        elif key == "device":
            value = device_value(getattr(field, "value", None), span, source)
        elif key == "category":
            candidates = requested_categories(source)
            if key in pending and CORRECTION.search(source):
                # Consider the explicit replacement from its own clause.
                candidates = requested_categories(source[span.start:])
            value = field.value if (
                candidates == {field.value} and field.value in requested_categories(span.text)
                and not is_withdrawn(span, source)
            ) else None
        else:
            if key in pending and (
                is_withdrawn(span, source) or WITHDRAWAL_COMMAND.search(span.text)
                or (FIELD_WORDS["description"].search(span.text) and RETRACTION.search(span.text))
            ):
                continue
            value = span.text
            if old and key not in pending:
                if matches_in(old, value):
                    continue
                value = f"{old}\n{value}"
        if value and not (key in pending and old and matches_in(old, value) and key in corrected) and len(value) <= 5000:
            changes[key] = value
            pending.discard(key)

    # A model suggestion without a quote needs an independent, explicit client request.
    if (
        "category" not in changes and extraction.uncited_category is not None
        and not draft.category and "category" not in pending
        and requested_categories(message) == {extraction.uncited_category}
    ):
        changes["category"] = extraction.uncited_category

    if "customer_name" not in changes and (not draft.customer_name or "customer_name" in pending):
        name = _recover_name(sources, prompts, history_allowed="customer_name" not in pending, old=draft.customer_name)
        if name:
            changes["customer_name"] = name
            pending.discard("customer_name")

    priority = read_priority(message)
    if priority.value is not None:
        changes["priority"] = priority.value
    elif not priority.ambiguous and (field := extraction.priority) and (
        draft.priority in (None, TicketPriority.UNSPECIFIED) or field.correction
    ):
        span = find_source(field.quote, sources, history_allowed=not draft.priority)
        if span and not is_withdrawn(span, sources[span.turn]):
            if read_priority(span.text).value == field.value:
                changes["priority"] = field.value

    return changes, frozenset(pending)
