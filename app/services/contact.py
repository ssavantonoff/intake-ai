import re
from dataclasses import dataclass

from app.services.phone import _IN_TEXT, mentions_phone_correction, normalize_phone
from app.services.source_text import DRAFT_ITEM_END

CONTACT = re.compile(
    r"\b(?:контакт(?:ный\s+номер)?|номер\s+телефона|телефон|мобильный|"
    r"для\s+связи|звоните|перезвоните|мой\s+номер)\b", re.I
)
IDENTIFIER = re.compile(
    r"\b(?:серийн\w*|артикул\w*|imei|s/n|sn|номер\s+(?:заказа|модели|заявки)|"
    r"код\s+(?:ошибки|заказа))\b", re.I
)
RETRACTED = re.compile(
    r"\b(?:старый|прежний|предыдущий|неактуальный|не)\s+"
    r"(?:(?:номер|контакт|телефон)\s*)?[:—-]?\s*$", re.I
)
REPLACEMENT = re.compile(r"\b(?:новый|другой|актуальный|правильный|теперь|вместо|замените|исправьте)\b", re.I)
WITHHELD = re.compile(
    r"\b(?:телефон(?:а)?|номер|контакт)\s+(?:(?:пока|больше|уже)\s+){0,2}(?:не\s+(?:оставляю|даю|указан|верен|мо[йяё]|"
    r"актуален|действует|работает|используйте|записан|сообщу|принадлежит)|удалите|"
    r"(?:телефона\s+)?(?:поменялся|сменился|уточню|указан\s+(?:неверно|с\s+ошибкой)))"
    r"|\b(?:удалите|уберите|забудьте|сотрите|не\s+используйте|(?:больше\s+)?не\s+звоните\s+(?:на|по))"
    r"\s+(?:(?:мой|моему|старый|старому|прошлый|прежнему|этот|этому)\s+)?"
    r"(?:номер(?:у|а)?|телефон(?:у|а)?|контакт(?:у|а)?)\b", re.I
)
BOUNDARY = re.compile(DRAFT_ITEM_END, re.I)
INVALID_CONTACT = re.compile(r"^\s*(?:[:—=]\s*)?\+?\d", re.I)
NOT_CONTACT = re.compile(
    r"\b(?:модел\w*|смартфон|сломал\w*|ремонт\w*|чинить|устройство|работает|"
    r"номер\s+(?:мастера|сервис\w*|магазина|курьера))\b", re.I
)
CONTEXT_NUMBER = re.compile(
    r"\b(?:новый|другой|актуальный|правильный|прежний|старый)\s+номер\b"
    r"(?!\s+(?:заказа|модели|заявки|детали|серии)\b)", re.I
)
FOREIGN_CONTACT = re.compile(r"\b(?:номер|телефон|контакт)\s+(?:мастера|сервис\w*|магазина|курьера)\b", re.I)
NAME_SEPARATOR = re.compile(r"\s*(?:[А-ЯЁA-Z][а-яёa-z-]+\s*){1,3},\s*")


@dataclass(frozen=True)
class Contact:
    value: str | None = None
    correction: bool = False
    unresolved: bool = False


def read_contact(
    message: str, *, asked: bool = False, previous: str | None = None, pending: bool = False,
) -> Contact:
    correction = mentions_phone_correction(message) or bool(WITHHELD.search(message))
    if previous:
        for clause in BOUNDARY.split(message):
            for item in _IN_TEXT.finditer(clause):
                if normalize_phone(item[0]) != normalize_phone(previous):
                    continue
                before, after = clause[:item.start()], clause[item.end():]
                if re.search(r"\bне\s+(?:звоните\s+(?:(?:по|на)\s+)?|используйте\s+)?$", before, re.I) or re.match(
                    r"\s*[,—:]?\s*(?:(?:уже|больше)\s+)?(?:не\s+(?:мой|актуален|действует|звоните|используйте|нужен)|неверен)\b", after, re.I,
                ):
                    correction = True
    correction |= any(
        (REPLACEMENT.search(part) and CONTACT.search(part) or CONTEXT_NUMBER.search(part))
        and not (NOT_CONTACT.search(part) or IDENTIFIER.search(part))
        for part in BOUNDARY.split(message)
    )
    candidates: set[str] = set()
    preferred: set[str] = set()
    rejected: set[str] = set()
    looks_invalid = False
    for clause in BOUNDARY.split(message):
        for label in CONTACT.finditer(clause):
            tail = clause[label.end():].lstrip(" :—=")
            looks_invalid |= bool(INVALID_CONTACT.match(tail) and not _IN_TEXT.match(tail))
        cursor = 0
        had_contact = False
        for match in _IN_TEXT.finditer(clause):
            prefix, suffix = clause[cursor:match.start()], clause[match.end():]
            cursor = match.end()
            number = normalize_phone(match[0])
            if number is None:
                continue
            if re.match(r"[-/\w]", suffix) or re.search(r"[-/\w]$", prefix):
                continue
            labels = sorted(
                [(item.start(), False) for item in IDENTIFIER.finditer(prefix)]
                + [(item.start(), True) for item in CONTACT.finditer(prefix)]
                + [(item.start(), True) for item in CONTEXT_NUMBER.finditer(prefix)]
            )
            if labels:
                had_contact = labels[-1][1]
            is_old = bool(RETRACTED.search(prefix)) or (
                bool(re.search(r"\b(?:старый|прежний|предыдущий)\b", prefix, re.I))
                and not REPLACEMENT.search(prefix)
            )
            if correction and previous and number == normalize_phone(previous):
                is_old = True
            if is_old:
                rejected.add(number)
                correction |= previous is not None
                continue
            withdrawal = WITHHELD.search(prefix)
            if (
                (labels and not had_contact) or FOREIGN_CONTACT.search(prefix)
                or (withdrawal and not REPLACEMENT.search(prefix[withdrawal.end():]))
                or re.match(r"\s*(?:—|:)\s*(?:серийн|артикул|imei)", suffix, re.I)
            ):
                rejected.add(number)
                continue
            standalone = not prefix.strip(" ,:—") and not suffix.strip(" ,:—")
            inline = NAME_SEPARATOR.fullmatch(prefix) and not IDENTIFIER.search(clause)
            labelled = had_contact or (asked and not NOT_CONTACT.search(clause) and not IDENTIFIER.search(clause))
            replacement = (pending or correction) and bool(REPLACEMENT.search(prefix)) and not IDENTIFIER.search(prefix)
            if standalone or labelled or inline or replacement:
                candidates.add(number)
                if replacement or (had_contact and REPLACEMENT.search(prefix)):
                    preferred.add(number)

    candidates -= rejected
    preferred -= rejected
    selected = preferred if correction and preferred else candidates
    if len(selected) == 1 and (not looks_invalid or preferred):
        number = next(iter(selected))
        if not (correction and number == previous):
            return Contact(number, correction)
    return Contact(correction=correction, unresolved=correction or len(selected) > 1 or looks_invalid)
