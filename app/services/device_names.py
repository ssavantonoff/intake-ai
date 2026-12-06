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
DEVICE_TYPES = {
    "видеокарта", "видеокамера", "игровая приставка", "камера", "клавиатура", "колонка",
    "компьютер", "микроволновка", "монитор", "наушники", "ноутбук", "планшет", "посудомоечная машина",
    "принтер", "приставка", "пылесос", "смартфон", "стиральная машина", "телевизор", "телефон",
    "фотоаппарат", "холодильник", "часы", "электросамокат",
}
DEVICE_FAMILIES = {"galaxy", "ideapad", "imac", "ipad", "iphone", "macbook", "pixel", "playstation", "thinkpad", "vivobook", "xbox"}
DEVICE_BRANDS = LAPTOP_BRANDS | {"apple", "canon", "lg", "panasonic", "philips", "sony", "toshiba", "самсунг", "сони"}
MODEL_SUFFIX = re.compile(
    r"[a-zа-яё]{1,8}[0-9][a-zа-яё0-9./+-]{0,16}|[0-9]{1,5}[a-zа-яё+]{0,4}|x|xr|xs|se|pro|max|plus|ultra|air|mini|fold|flip"
)
DEVICE_ALTERNATIVE = "|".join(map(re.escape, sorted(DEVICE_TYPES | DEVICE_FAMILIES | DEVICE_ALIASES.keys())))
BEFORE_AMBIGUITY = re.compile(
    rf"\b(?:не|или|либо)\s+(?:(?:мой|моя|наш|этот|эту|стар\w+|нов\w+)\s+)?$|/\s*$"
    rf"|\b(?:{DEVICE_ALTERNATIVE})\s+и\s+$", re.IGNORECASE,
)
AFTER_AMBIGUITY = re.compile(
    rf"(?:\s*,?\s+(?:или|либо)\b|\s*/|\s+и\s+(?:{DEVICE_ALTERNATIVE})\b)", re.IGNORECASE
)
BEFORE_PHONE_DAMAGE = re.compile(r"\b(?:сломал\w*|разбил\w*|уронил\w*|залил\w*)\s+(?:(?:мой|свой)\s+)?$", re.IGNORECASE)
AFTER_PHONE_DAMAGE = re.compile(r"\s+(?:сломал\w*|разбил\w*|треснул\w*|не\s+(?:включается|заряжается|работает))\b", re.IGNORECASE)
MODEL_REPLY = re.compile(r"(?:(?:это|у меня)\s+|(?:марка|модель)\s*[:—]\s*)?(.+?)\s*[.!]?", re.I)
UNKNOWN_MODEL = re.compile(
    r"(?:(?:к сожалению|честно говоря)\s*,\s*)?"
    r"(?:(?:точную\s+)?(?:модель|марку|производителя)\s+)?"
    r"(?:не\s+(?:знаю|помню|могу\s+(?:сказать|посмотреть|определить))|без\s+понятия)"
    r"(?:\s*[,—:]\s*(?:ни\s+)?)?"
    r"(?:\s*(?:точную\s+)?(?:модель|марку|производителя)(?:\s+(?:и|ни)\s+(?:модель|марку|производителя))?)?"
    r"\s*[.!]?", re.I,
)
MODEL_WORD = re.compile(r"[a-z][a-z0-9-]{1,19}")
NUMBERED_MODEL = re.compile(r"[0-9]{1,5}[a-zа-яё][a-zа-яё0-9./+-]{0,15}")
MODEL_SUBJECT = re.compile(r"\b(?:модель|марку|производителя)\b", re.I)


def generic_device(value: str | None) -> str | None:
    if not value:
        return None
    name = " ".join(value.casefold().split())
    name = DEVICE_ALIASES.get(name, name)
    if name not in DEVICE_TYPES:
        stem = re.sub(r"(?:ом|[аеуы])$", "", name)
        name = DEVICE_ALIASES.get(stem, stem)
    return name if name in DEVICE_TYPES else None


def without_model_decline(message: str, *, prompted: bool) -> str | None:
    if prompted and UNKNOWN_MODEL.fullmatch(message):
        return ""
    clauses = re.split(r"[.!?;\n]|,\s*(?:а|но)\s+", message, flags=re.I)
    remaining = [
        clause.strip() for clause in clauses
        if not (MODEL_SUBJECT.search(clause) and UNKNOWN_MODEL.fullmatch(clause.strip()))
    ]
    return ". ".join(remaining) if len(remaining) != len(clauses) else None


def model_in_reply(device: str, message: str) -> str | None:
    """Keep the known type and accept a short, unambiguous answer to the model question."""
    match = MODEL_REPLY.fullmatch(message.strip())
    if not match:
        return None
    detail = match[1]
    parts = detail.split()
    if not parts or any(not DEVICE_WORD.fullmatch(word) for word in parts):
        return None
    typed = False
    for count in (2, 1):
        if len(parts) >= count and (kind := generic_device(" ".join(parts[:count]))):
            if kind != generic_device(device):
                return None
            parts = parts[count:]
            typed = True
            break
    words = _signature(parts)
    if not 1 <= len(words) <= 5:
        return None
    has_model_number = any(
        NUMBERED_MODEL.fullmatch(word) or (MODEL_SUFFIX.fullmatch(word) and re.search(r"\d", word)) for word in words
    )
    if words[0] not in DEVICE_BRANDS | DEVICE_FAMILIES and not (
        has_model_number and (len(words) > 1 or re.search(r"[a-zа-яё]", words[0]))
    ):
        return None
    if not all(
        word in DEVICE_BRANDS | DEVICE_FAMILIES or MODEL_SUFFIX.fullmatch(word)
        or NUMBERED_MODEL.fullmatch(word) or (has_model_number and MODEL_WORD.fullmatch(word)) for word in words
    ):
        return None
    combined = detail if typed else f"{device} {detail}"
    return combined if len(combined) <= 200 else None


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


def device_from_quote(quote: str, message: str) -> str | None:
    # Recovery is for a device name, not a sentence, a bare brand or free-form prose.
    try:
        value = DEVICE_VALUE.validate_python(quote)
    except ValidationError:
        return None
    words = _signature(value.split())
    branded = words[0] in DEVICE_BRANDS
    rest = words[1:] if branded else words
    device_type = ""
    for count in (2, 1):
        prefix = " ".join(rest[:count])
        if count == 1 and prefix not in DEVICE_TYPES:
            prefix = re.sub(r"(?:ом|[аеу])$", "", prefix)
        if prefix in DEVICE_TYPES:
            device_type, rest = prefix, rest[count:]
            break
    if device_type and rest and rest[0] in DEVICE_BRANDS:
        branded = True
        rest = rest[1:]
    family = bool(rest and rest[0] in DEVICE_FAMILIES)
    if family:
        rest = rest[1:]
    if not (device_type or family) or any(not MODEL_SUFFIX.fullmatch(word) for word in rest):
        return None

    for match in re.finditer(rf"(?<!\w){re.escape(quote)}(?!\w)", message):
        before, after = message[:match.start()], message[match.end():]
        if BEFORE_AMBIGUITY.search(before) or AFTER_AMBIGUITY.match(after):
            continue
        if device_type == "телефон" and not (branded or family) and not (
            BEFORE_PHONE_DAMAGE.search(before) or AFTER_PHONE_DAMAGE.match(after)
        ):
            continue
        return value
    return None
