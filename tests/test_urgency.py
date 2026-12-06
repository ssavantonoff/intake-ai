import pytest

from app.models.enums import TicketPriority
from app.services.urgency import read_priority


@pytest.mark.parametrize(("message", "expected"), [
    ("Телевизор треснул, по срокам не горит.", TicketPriority.LOW),
    ("Это не срочно, можно на следующей неделе.", TicketPriority.LOW),
    ("Могу подождать", TicketPriority.LOW),
    ("Ремонт не к спеху", TicketPriority.LOW),
    ("Можно отложить на следующую неделю", TicketPriority.LOW),
    ("Нужно починить до завтра", TicketPriority.HIGH),
    ("Надо отремонтировать телевизор к утру!", TicketPriority.HIGH),
    ("Почините как можно скорее", TicketPriority.HIGH),
    ("Нужно отремонтировать экран сегодня", TicketPriority.HIGH),
    ("Необходимо восстановить айфон к завтрашнему утру", TicketPriority.HIGH),
    ("Ремонт нужен до конца дня", TicketPriority.HIGH),
    ("Обычная срочность", TicketPriority.NORMAL),
    ("Не срочно. Точнее, нужно починить до завтра", TicketPriority.HIGH),
    ("Нужно до завтра. Передумал, можно на следующей неделе", TicketPriority.LOW),
    ("Раньше было срочно, теперь могу подождать", TicketPriority.LOW),
    ("Не срочно, но теперь мне нужно починить до завтра", TicketPriority.HIGH),
])
def test_priority_detects_clear_wording_and_corrections(message: str, expected: TicketPriority) -> None:
    result = read_priority(message)
    assert result.value is expected and not result.ambiguous


@pytest.mark.parametrize("message", [
    "Не нужно чинить срочно",
    "Срочный ремонт не нужен",
    "Не нужно починить до завтра",
    "Не обязательно до завтра",
    "Если срочно, сколько это будет стоить?",
    "Не уверен, что срочно",
    "Срочно?",
    "Не срочно, но нужно отремонтировать к утру",
    "Не срочно, вчера уронил телефон, теперь экран полосит. Нужно починить до завтра.",
])
def test_priority_vetoes_negation_questions_and_conflicting_deadlines(message: str) -> None:
    result = read_priority(message)
    assert result.value is None and result.ambiguous


@pytest.mark.parametrize("message", [
    "На телевизоре не горит экран",
    "Вчера сломался телевизор",
    "Телефон работает до завтра, потом разряжается",
])
def test_priority_does_not_infer_deadline_from_device_symptoms(message: str) -> None:
    result = read_priority(message)
    assert result.value is None and not result.ambiguous
