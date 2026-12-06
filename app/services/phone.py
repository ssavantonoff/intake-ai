import re

_FORMAT = (
    r"(?:(?:\+7|[78])[ \u00a0-]?)?(?:\([2-9][0-9]{2}\)|[2-9][0-9]{2})"
    r"[ \u00a0-]?[0-9]{3}[ \u00a0-]?[0-9]{2}[ \u00a0-]?[0-9]{2}"
)
_IN_TEXT = re.compile(rf"(?<![\d+]){_FORMAT}(?!\d)")
_CORRECTION = re.compile(
    r"\b(?:новый|другой|правильный|актуальный)\s+(?:контактный\s+номер|номер\s+телефона)\b"
    r"|\b(?:новый|другой|правильный|актуальный)\s+телефон\b\s*"
    r"(?:для\s+связи\b|[:—-]?\s*(?:\+7[\s(-]*[0-9]|[0-9]{5,}))"
    r"|\b(?:старый|прежний)\s+(?:контактный\s+номер|номер\s+телефона)\s+(?:неверен|неактуален|уже\s+не\s+действует)\b"
    r"|\b(?:сменил[аи]?|поменял[аи]?|заменил[аи]?|изменил[аи]?|уточню|исправ(?:ь|ьте)|обнови(?:те)?)\s+"
    r"(?:свой\s+|мой\s+)?(?:контактный\s+номер|номер\s+телефона)\b",
    re.IGNORECASE,
)


def normalize_phone(value: str) -> str | None:
    if not re.fullmatch(_FORMAT, value.strip()):
        return None
    digits = re.sub(r"[^0-9]", "", value)
    return "+7" + digits[-10:]


def phone_is_quoted(canonical: str, quote: str) -> bool:
    return any(normalize_phone(match[0]) == canonical for match in _IN_TEXT.finditer(quote))


def mentions_phone_correction(message: str) -> bool:
    return _CORRECTION.search(message) is not None
