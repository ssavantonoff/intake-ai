import re
from collections.abc import Sequence
from dataclasses import dataclass


# A comma inside a value stays literal. A comma before another labelled field starts a new item.
DRAFT_FIELD_LABEL = (
    r"(?:имя|телефон|номер\s+телефона|контакт(?:ный\s+номер)?|"
    r"устройство|модель|марка|описание|обстоятельства|симптомы|категория|цель|приоритет|срочность)\s*[:—]"
)
DRAFT_ITEM_END = rf"[.!?;\n]|,(?=\s*{DRAFT_FIELD_LABEL})"


@dataclass(frozen=True)
class SourceSpan:
    turn: int
    start: int
    end: int
    text: str


def matches_in(text: str, quote: str, turn: int = 0) -> list[SourceSpan]:
    words = quote.split()
    if not words:
        return []
    pattern = r"\s+".join(map(re.escape, words))
    if re.match(r"\w", words[0]):
        pattern = r"(?<!\w)" + pattern
    if re.search(r"\w$", words[-1]):
        pattern += r"(?!\w)"
    # Count overlapping occurrences when deciding whether a source is unique.
    return [
        SourceSpan(turn, match.start(1), match.end(1), match[1])
        for match in re.finditer(f"(?=({pattern}))", text, re.IGNORECASE)
    ]


def find_source(quote: str, sources: Sequence[str], *, history_allowed: bool) -> SourceSpan | None:
    latest = len(sources) - 1
    current = matches_in(sources[latest], quote, latest)
    if current or not history_allowed:
        return current[0] if len(current) == 1 else None
    prior = [
        span for turn, message in enumerate(sources[:-1])
        for span in matches_in(message, quote, turn)
    ]
    return prior[0] if len(prior) == 1 else None
