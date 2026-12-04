import re

_FORMAT = (
    r"(?:(?:\+7|[78])[ \u00a0-]?)?(?:\([2-9][0-9]{2}\)|[2-9][0-9]{2})"
    r"[ \u00a0-]?[0-9]{3}[ \u00a0-]?[0-9]{2}[ \u00a0-]?[0-9]{2}"
)
_IN_TEXT = re.compile(rf"(?<![\d+]){_FORMAT}(?!\d)")


def normalize_phone(value: str) -> str | None:
    if not re.fullmatch(_FORMAT, value.strip()):
        return None
    digits = re.sub(r"[^0-9]", "", value)
    return "+7" + digits[-10:]


def phone_is_quoted(canonical: str, quote: str) -> bool:
    return any(normalize_phone(match[0]) == canonical for match in _IN_TEXT.finditer(quote))
