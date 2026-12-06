import re
from dataclasses import dataclass

from app.models.enums import TicketPriority

_LOW = re.compile(
    r"\b(?:не\s+(?:очень\s+|особо\s+)?срочн(?:о|ый|ая|ое|ые)|срочности\s+нет|без\s+срочности|"
    r"(?:по|со)\s+срок(?:ам|ами)\s+не\s+горит|сроки\s+не\s+горят|не\s+к\s+спеху|"
    r"не\s+(?:спешу|тороплюсь|спешите|торопитесь)|"
    r"(?:могу|можем|можно)\s+подождать|"
    r"(?:можно|могу|можем)\s+(?:(?:отложить|сделать|починить|прийти|забрать)\s+)?на\s+следующ(?:ей|ую)\s+недел(?:е|ю))\b"
)
_NEEDED = r"нуж(?:ен|н[оаы])"
_DEADLINE = (
    r"(?:сегодня|к\s+(?:завтра|утру|вечеру|концу\s+дня|завтрашнему\s+(?:утру|вечеру|дню))|"
    r"до\s+(?:завтра|утра|вечера|конца\s+дня|(?:сегодняшнего|завтрашнего)\s+(?:утра|вечера)))"
)
_HIGH = re.compile(
    rf"\b(?:срочн(?:о|ый|ая|ое|ые)|как\s+можно\s+скорее|"
    rf"(?:{_NEEDED}|надо|необходимо|требуется|не\s+(?:{_NEEDED}|надо|обязательно))\s+"
    rf"(?:(?:починить|отремонтировать|восстановить|сделать|закончить|получить|забрать|успеть)\s+"
    rf"(?:[\w-]+\s+){{0,4}})?{_DEADLINE}|не\s+(?:позднее|позже)\s+(?:завтра|сегодняшнего\s+вечера))\b"
)
_NORMAL = re.compile(r"\b(?:обычная\s+срочность|срочность\s+обычная|средний\s+приоритет|в\s+обычном\s+порядке)\b")
_CLAUSE = re.compile(r"[^.!?;,\n]+\??")
_WITHDRAWN = re.compile(
    r"\bне(?:\s+(?:очень|совсем|особо|обязательно))?\s*$"
    rf"|\bне\s+(?:{_NEEDED}|надо|обязательно|требуется)\s+(?:[\w-]+\s+){{0,4}}$"
)
_HEDGE = re.compile(r"\b(?:если|может\s+быть|возможно|наверное|гипотетически|раньше|прежде)\b")
_DOUBT = re.compile(r"\bне\s+(?:уверен[аы]?|знаю|думаю)\s*,?\s*(?:(?:что|насколько|нужно\s+ли)\s+)?$")
_NEGATION_AFTER = re.compile(
    r"\s+(?:ли\b|(?:(?:ремонт|обслуживание|диагностика)\s+)?"
    rf"не\s+(?:надо|{_NEEDED}|обязательн\w*|требу\w*|критич\w*)\b)"
)
_CORRECTION = re.compile(
    r"\b(?:точнее|поправка|исправление|уточнение|передумал[аи]?|"
    r"(?:теперь|все[ -]таки|на\s+самом\s+деле)(?=\s+(?:(?:мне|нам)\s+)?"
    r"(?:срочно|не\s+срочно|нужно|надо|можно|могу|не\s+спешу)\b))\b"
)


@dataclass(frozen=True)
class PriorityReading:
    value: TicketPriority | None = None
    ambiguous: bool = False


def _read_clauses(text: str) -> PriorityReading:
    priorities: set[TicketPriority] = set()
    uncertain = False
    patterns = ((TicketPriority.LOW, _LOW), (TicketPriority.NORMAL, _NORMAL), (TicketPriority.HIGH, _HIGH))
    for segment in _CLAUSE.finditer(text):
        clause = segment[0]
        low_spans = [match.span() for match in _LOW.finditer(clause)]
        for priority, pattern in patterns:
            for match in pattern.finditer(clause):
                if priority is TicketPriority.HIGH and any(
                    start < match.end() and match.start() < end for start, end in low_spans
                ):
                    continue
                before = clause[:match.start()]
                position = segment.start() + match.start()
                context = text[max(0, position - 70):position]
                if (
                    clause.endswith("?") or _HEDGE.search(before) or _WITHDRAWN.search(before)
                    or _DOUBT.search(context) or _NEGATION_AFTER.match(clause[match.end():])
                    or (priority is TicketPriority.HIGH and match[0].startswith("не ")
                        and not match[0].startswith(("не позже ", "не позднее ")))
                ):
                    uncertain = True
                else:
                    priorities.add(priority)
    if len(priorities) == 1:
        return PriorityReading(value=priorities.pop())
    return PriorityReading(ambiguous=uncertain or bool(priorities))


def read_priority(message: str) -> PriorityReading:
    text = message.casefold().replace("ё", "е")
    for correction in reversed(list(_CORRECTION.finditer(text))):
        revised = _read_clauses(text[correction.end():])
        if revised.value is not None or revised.ambiguous:
            return revised
    return _read_clauses(text)
