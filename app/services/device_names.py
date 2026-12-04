import re

from pydantic import TypeAdapter, ValidationError

from app.schemas.ticket import Device

DEVICE_ALIASES = {
    "айфон": "iphone",
    "айпад": "ipad",
    "макбук": "macbook",
    "асус": "asus",
    "эйсус": "asus",
    "леново": "lenovo",
    "эйсер": "acer",
    "ноут": "ноутбук",
    "лэптоп": "ноутбук",
    "laptop": "ноутбук",
}
LAPTOP_BRANDS = {"acer", "asus", "dell", "hp", "huawei", "lenovo", "msi", "samsung", "xiaomi"}
DEVICE_WORD = re.compile(r"\w+(?:[-./]\w+)*\+*")
DEVICE_VALUE = TypeAdapter(Device)


def _signature(words: list[str]) -> list[str]:
    folded = [word.casefold() for word in words]
    normalized = [DEVICE_ALIASES.get(word, word) for word in folded]
    # Only the adjacent type and brand may change places. Model details keep their order.
    if len(normalized) >= 2 and normalized[0] == "ноутбук" and normalized[1] in LAPTOP_BRANDS:
        normalized[0], normalized[1] = normalized[1], normalized[0]
    return normalized


def quoted_device(value: str, quote: str) -> str | None:
    exact = re.search(
        rf"(?<![\w+])(?<!\w[-./]){re.escape(value)}(?![\w+]|[-./]\w)", quote, re.IGNORECASE
    )
    if exact is not None:
        return exact[0]

    words = value.split()
    if not words or any(not DEVICE_WORD.fullmatch(word) for word in words):
        return None

    expected = _signature(words)
    tokens = list(DEVICE_WORD.finditer(quote))
    for start in range(len(tokens) - len(words) + 1):
        window = tokens[start:start + len(words)]
        original = quote[window[0].start():window[-1].end()]
        quoted_words = [token[0] for token in window]
        if original.split() == quoted_words and _signature(quoted_words) == expected:
            try:
                return DEVICE_VALUE.validate_python(original)
            except ValidationError:
                continue
    return None
