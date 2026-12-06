import re
from collections.abc import Sequence

from app.ai.provider import ChatTurn, Extraction
from app.models.enums import MessageRole, TicketPriority
from app.schemas.ticket import TicketDraft
from app.services.contact import CONTACT, read_contact
from app.services.device_names import (
    AFTER_AMBIGUITY, BEFORE_AMBIGUITY, DEVICE_ALIASES, DEVICE_BRANDS, DEVICE_TYPES, DEVICE_VALUE,
    DEVICE_WORD, device_from_quote, quoted_device,
)
from app.services.intake_evidence import (
    ACTION, CORRECTION, FIELD_WORDS, INTENTS, NAME_CLAIM, RETRACTION, WITHDRAWAL_COMMAND,
    negated_intent, requested_categories,
)
from app.services.phone import normalize_phone, phone_is_quoted
from app.services.source_text import DRAFT_ITEM_END, SourceSpan, find_source, matches_in
from app.services.urgency import read_priority

REQUIRED = ("device", "description", "customer_name", "phone", "category")
QUESTION_VOICES = {
    "device": ("Какое устройство у вас?", "Напишите тип и модель устройства."),
    "description": ("Что вы хотите сделать или узнать? Если с устройством что-то происходит, опишите это.",
                    "Расскажите подробнее, с чем вам помочь."),
    "customer_name": ("Как к вам обращаться?", "Напишите имя для заявки."),
    "phone": ("Укажите контактный телефон, например +7 (900) 123-45-67.",
              "Укажите контактный телефон для связи. Можно написать только номер."),
    "category": ("Какой помощи вы ждёте от сервисного центра?",
                 "Какой результат вы хотите получить?"),
}
OFF_TOPIC = "Я могу помочь с заявкой в сервисный центр. Расскажите, с чем нужна помощь."
WAITING = "Когда будете готовы, пришлите недостающие данные одним сообщением."
PHONE_QUESTION = re.compile(r"(?:телефон|номер\s+для\s+связи)", re.I)
NAME_FOLLOWUP = re.compile(r"[А-ЯЁA-Z][а-яёa-z]+(?:[- ][А-ЯЁA-Z][а-яёa-z]+){0,2}[.!]?")
TYPED_DEVICES = DEVICE_TYPES | {"пк", "проектор", "сканер", "роутер", "мфу"}
CLAUSE_END = re.compile(r"[.!?;\n]")
DRAFT_ITEM_BOUNDARY = re.compile(DRAFT_ITEM_END, re.I)

CONTRAST = re.compile(r"\bне\b[^.!?;\n]*?[,—]\s*а\s+", re.I)
CORRECTED_CONDITION = re.compile(
    r"\b(?P<subject>[а-яё][а-яё-]{3,})\s+"
    r"(?:цел[аоы]?|исправ(?:ен|на|но|ны)|(?:нормально|исправно)\s+работает|"
    r"не\s+(?:сломан|разбит|поврежд[её]н)[аоы]?)\b", re.I,
)
UNSCOPED_RETRACTION = re.compile(
    r"^\s*(?:я\s+)?(?:ошиб(?:ся|лась)|перепутал[аи]?|указал[аи]?\s+неверно|"
    r"сказал[аи]?\s+неверно|не\s+так\s+написал[аи]?|это\s+(?:неверно|не\s+то)|указанные\s+данные\s+неверны)\s*(?:[,.:;!]|$)", re.I
)
MISSING_DETAIL = re.compile(
    r"^(?:не\s+знаю|не\s+помню|пока\s+неясно|(?:пока\s+)?нет\s+данных|"
    r"(?:позже\s+)?(?:уточню|сообщу|напишу)(?:\s+позже)?)[.!]?\s*$", re.I
)
REPLACEMENT_LABELS = {
    key: re.compile(rf"\b(?:{labels})\s*[:—]\s*(?P<value>[^.!?;\n]+?)(?={DRAFT_ITEM_END}|$)", re.I)
    for key, labels in {
        "device": "устройство|модель|марка",
        "description": "описание|обстоятельства|симптомы",
    }.items()
}


def asked_questions(reply: str) -> frozenset[str]:
    return frozenset(voice for voices in QUESTION_VOICES.values() for voice in voices if voice in reply)


def next_questions(
    missing: Sequence[str], history: Sequence[ChatTurn], already_asked: frozenset[str] = frozenset(),
    *, limit: int = 2,
) -> str:
    asked = [turn.content for turn in history if turn.role == MessageRole.ASSISTANT]
    questions = []
    for field in missing:
        for question in QUESTION_VOICES[field]:
            if question not in already_asked and not any(question in reply for reply in asked):
                questions.append(question)
                break
        if len(questions) == limit:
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


def _same_value(left: str, right: str) -> bool:
    return " ".join(left.casefold().split()) == " ".join(right.casefold().split())


def correction_fields(message: str, draft: TicketDraft) -> set[str]:
    """Find a withdrawal or a revision from the client text, without model flags."""
    targets = set()
    contact = read_contact(message, previous=draft.phone)
    if contact.correction or (
        draft.phone and CONTACT.search(message)
        and (contact.unresolved or (contact.value and contact.value != normalize_phone(draft.phone)))
    ):
        targets.add("phone")
    if draft.customer_name and any(
        not _same_value(claim["name"], draft.customer_name) for claim in NAME_CLAIM.finditer(message)
    ):
        targets.add("customer_name")

    for key, label in REPLACEMENT_LABELS.items():
        old = getattr(draft, key)
        if old and any(
            not _same_value(match["value"].strip(), old)
            and not re.search(r"\b(?:ещ[её]|также|добавлю)\s+$", message[:match.start()], re.I)
            for match in label.finditer(message)
        ):
            targets.add(key)

    for clause in CLAUSE_END.split(message):
        revised = bool(CORRECTION.search(clause) or RETRACTION.search(clause) or CONTRAST.search(clause))
        for key in ("customer_name", "device", "description"):
            old = getattr(draft, key)
            if old and any(
                is_withdrawn(span, clause) for part in old.splitlines() for span in matches_in(clause, part)
            ):
                targets.add(key)
            if revised and FIELD_WORDS[key].search(clause):
                targets.add(key)
            if old and revised and any(matches_in(clause, part) for part in old.splitlines()):
                targets.add(key)
            if key == "device" and old and CONTRAST.search(clause):
                for token in DEVICE_WORD.findall(old):
                    if len(token) >= 3 and any(is_withdrawn(span, clause) for span in matches_in(clause, token)):
                        targets.add(key)
                        break
        if revised and draft.description and any(
            matches_in(draft.description, statement["subject"]) and not matches_in(draft.description, statement[0])
            for statement in CORRECTED_CONDITION.finditer(clause)
        ):
            targets.add("description")
        if revised and FIELD_WORDS["category"].search(clause):
            targets.add("category")
        if draft.category:
            intent = requested_categories(clause)
            old_intent = INTENTS[draft.category]
            withdraws_intent = old_intent.search(clause) and (
                RETRACTION.search(clause) or WITHDRAWAL_COMMAND.search(clause) or negated_intent(clause, draft.category)
            )
            if withdraws_intent or (revised and intent and intent != {draft.category}):
                targets.add("category")

    if not targets and draft.description and not (CONTACT.search(message) or ACTION.search(message)):
        if re.match(r"^\s*нет\s*[,.:]", message, re.I) and re.search(r"\b(?:точнее|на\s+самом\s+деле)\b", message, re.I):
            targets.add("description")
    if not targets and UNSCOPED_RETRACTION.search(message):
        # The client withdrew earlier information, but did not identify which value.
        targets.update(key for key in REQUIRED if getattr(draft, key))
    return targets


def confirmed_withdrawals(message: str, draft: TicketDraft, extraction: Extraction) -> set[str]:
    result = set()
    for key, quote in extraction.withdrawals.items():
        span = find_source(quote, [message], history_allowed=False)
        if span and not UNSCOPED_RETRACTION.fullmatch(span.text) and key in correction_fields(span.text, draft):
            result.add(key)
    return result


def is_withdrawn(span: SourceSpan, message: str) -> bool:
    before = message[:span.start]
    after = message[span.end:]
    return bool(
        re.search(r"\b(?:не|кроме|вместо|раньше|ранее|прежн(?:ий|яя|ее)|не\s+указывайте)\s+(?:(?:мой|моя|моё|этот)\s+)?$", before, re.I)
        or re.match(r"^\s*[,—:]?\s*(?:(?:мне|уже|больше)\s+)*(?:не\s+(?:мо[йяё]|актуальн\w*|верн\w*|нуж\w*|треб\w*)|неверн\w*|ошибочн\w*|неправильн\w*)\b", after, re.I)
        or WITHDRAWAL_COMMAND.search(DRAFT_ITEM_BOUNDARY.split(before)[-1])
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


def _labelled_device(span: SourceSpan, message: str) -> str | None:
    if value := device_value(None, span, message):
        return value
    # A client-labelled name can include an unfamiliar manufacturer or model family.
    if AFTER_AMBIGUITY.match(message[span.end:]) or BEFORE_AMBIGUITY.search(message[:span.start]):
        return None
    words = span.text.split()
    if not 3 <= len(words) <= 7 or len(span.text) > 200:
        return None
    for count in (2, 1):
        type_name = " ".join(words[:count]).casefold()
        type_name = DEVICE_ALIASES.get(type_name, type_name)
        model = words[count:]
        if (
            type_name in TYPED_DEVICES and model
            and all(re.fullmatch(r"[a-z0-9][a-z0-9.+-]*", word, re.I) for word in model)
            and (
                any(re.search(r"[0-9]", word) for word in model)
                or (2 <= len(model) <= 3 and model[0].casefold() in DEVICE_BRANDS
                    and all(word[0].isupper() for word in model[1:]))
            )
        ):
            return DEVICE_VALUE.validate_python(span.text)
    return None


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


def eligible_source(
    key: str, quote: str, sources: Sequence[str], draft: TicketDraft,
    pending: set[str] | frozenset[str] = frozenset(),
) -> SourceSpan | None:
    span = find_source(quote, sources, history_allowed=not getattr(draft, key) and key not in pending)
    if span and not any(
        _superseded(key, sources[span.turn], later, draft) or UNSCOPED_RETRACTION.search(later)
        for later in sources[span.turn + 1:]
    ):
        return span
    return None


def merge_grounded(
    draft: TicketDraft, history: Sequence[ChatTurn], pending_fields: frozenset[str],
    message: str, extraction: Extraction,
) -> tuple[dict[str, str], frozenset[str]]:
    changes: dict[str, str] = {}
    pending = set(pending_fields)
    withdrawals = confirmed_withdrawals(message, draft, extraction)
    corrected = correction_fields(message, draft) | withdrawals
    for key in ("customer_name", "device", "description", "category"):
        field = getattr(extraction, key) or (extraction.device_evidence if key == "device" else None)
        if (
            field and field.correction and (CORRECTION.search(message) or RETRACTION.search(message) or CONTRAST.search(message))
            and find_source(field.quote, [message], history_allowed=False)
        ):
            corrected.add(key)
    pending.update(corrected)
    sources, prompts = client_turns(history, message)

    phone, pending_phone = _ground_contact(draft, pending, sources, prompts, extraction)
    if "phone" in withdrawals:
        phone, pending_phone = None, True
    if phone:
        changes["phone"] = phone
    if pending_phone:
        pending.add("phone")
    else:
        pending.discard("phone")

    for key in ("customer_name", "device", "description", "category"):
        old = getattr(draft, key)
        field = getattr(extraction, key) or (extraction.device_evidence if key == "device" else None)
        if key in withdrawals or not field or (old and key not in pending and key != "description"):
            continue
        # Older client text can fill a gap, but never resolve a current withdrawal or replace saved data.
        span = eligible_source(key, field.quote, sources, draft, pending)
        if not span:
            continue
        source = sources[span.turn]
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
            value = field.value if (
                candidates == {field.value} and field.value in requested_categories(span.text)
                and not is_withdrawn(span, source)
            ) else None
        else:
            if key in pending and (
                is_withdrawn(span, source) or WITHDRAWAL_COMMAND.search(span.text)
                or MISSING_DETAIL.fullmatch(span.text) or UNSCOPED_RETRACTION.fullmatch(span.text)
                or FIELD_WORDS["description"].fullmatch(span.text)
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

    if "category" in pending and "category" not in withdrawals:
        candidates = requested_categories(message)
        if len(candidates) == 1:
            category = next(iter(candidates))
            if category != draft.category or "category" not in corrected:
                changes["category"] = category
                pending.discard("category")

    for key, label in REPLACEMENT_LABELS.items():
        if key not in pending or key in withdrawals:
            continue
        labels = list(label.finditer(message))
        labelled = len(labels) == 1
        if labelled:
            proposed = labels[0]["value"].strip()
        elif key == "device" and key in corrected and (contrast := CONTRAST.search(message)):
            proposed = CLAUSE_END.split(message[contrast.end():], maxsplit=1)[0].strip()
        else:
            continue
        span = find_source(proposed, [message], history_allowed=False)
        if not span or is_withdrawn(span, message) or RETRACTION.search(span.text):
            continue
        if key == "device":
            value = _labelled_device(span, message) if labelled else device_value(None, span, message)
        else:
            value = span.text
        if (
            value and not MISSING_DETAIL.fullmatch(value) and not CORRECTION.search(value)
            and not _same_value(value, getattr(draft, key) or "")
        ):
            changes[key] = value
            pending.discard(key)

    if (
        "customer_name" not in changes and "customer_name" not in withdrawals
        and (not draft.customer_name or "customer_name" in pending)
    ):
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
