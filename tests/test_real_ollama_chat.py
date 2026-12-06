import os

import pytest
from sqlalchemy import select

from app.models import Ticket
from app.routers.chat import CSRF_HEADER

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(os.environ.get("RUN_REAL_OLLAMA") != "1", reason="Требуется запущенная локальная Ollama"),
]


async def conversation(client):
    response = await client.get("/api/chat/history")
    assert response.status_code == 200
    return {CSRF_HEADER: response.json()["csrf_token"]}


async def send(client, headers, message):
    response = await client.post("/api/chat/message", headers=headers, json={"message": message})
    assert response.status_code == 200, response.text
    return response.json()


async def edit(client, headers, draft, fields):
    result = await client.patch(
        "/api/chat/draft", headers=headers, json={"revision": draft["revision"], "fields": fields},
    )
    assert result.status_code == 200, result.text
    return result.json()


async def confirm(client, headers, draft):
    assert draft["missing_fields"] == [], draft
    result = await client.post("/api/chat/confirm", headers=headers, json={"revision": draft["revision"]})
    assert result.status_code == 200, result.text
    return result.json()


async def test_real_ollama_repair_with_a_contact_correction(client, application):
    headers = await conversation(client)
    first = await send(
        client, headers, "Нужен ремонт. Диктофон Olympus WS-853 после падения перестал включаться. Контакт 9010000121.",
    )
    assert first["ticket_id"] is None
    second = await send(client, headers, "Меня зовут Валерий. Старый телефон не используйте, новый напишу позже.")
    assert second["ticket_id"] is None
    with application.state.session_factory() as session:
        assert session.scalar(select(Ticket)) is None
    final = await send(client, headers, "Новый номер для связи: 9010000122.")
    assert final["ticket_id"] is None
    preview = final["draft"]
    assert preview["fields"]["phone"] == "+79010000122"
    assert preview["fields"]["customer_name"] == "Валерий"
    assert "WS-853" in (preview["fields"]["device"] or "")
    edited = await edit(client, headers, preview, {"device": "Диктофон Olympus WS-853"})
    old = await client.post("/api/chat/confirm", headers=headers, json={"revision": preview["revision"]})
    assert old.status_code == 409
    final = await confirm(client, headers, edited)
    assert final["state"] == "completed", final
    with application.state.session_factory() as session:
        ticket = session.get(Ticket, final["ticket_id"])
        assert ticket.customer_name == "Валерий"
        assert ticket.device == "Диктофон Olympus WS-853"
        assert ticket.phone == "+79010000122"
        assert ticket.category == "repair"
        assert "после падения" in ticket.description


async def test_real_ollama_consultation_ignores_serial_number(client, application):
    headers = await conversation(client)
    first = await send(
        client, headers,
        "Кофемолка Bosch TSM6A013B стала сильно вибрировать. Подскажите, сколько стоит её проверка? Серийный номер 9010000145.",
    )
    assert first["ticket_id"] is None
    assert first["draft"]["fields"]["phone"] is None
    final = await send(client, headers, "Меня зовут Инна. Для связи 9010000146.")
    assert final["ticket_id"] is None
    preview = final["draft"]
    assert preview["fields"]["phone"] == "+79010000146"
    assert preview["fields"]["customer_name"] == "Инна"
    with application.state.session_factory() as session:
        assert session.scalar(select(Ticket)) is None
    # The client supplies missing fields and corrects any incomplete extraction in the preview.
    edited = await edit(client, headers, preview, {
        "device": "Кофемолка Bosch TSM6A013B",
        "description": "Кофемолка стала сильно вибрировать. Хочу узнать, сколько стоит её проверка.",
        "category": "consultation",
    })
    final = await confirm(client, headers, edited)
    assert final["state"] == "completed", final
    with application.state.session_factory() as session:
        ticket = session.get(Ticket, final["ticket_id"])
        assert ticket.device == "Кофемолка Bosch TSM6A013B"
        assert ticket.phone == "+79010000146"
        assert ticket.category == "consultation"
        assert "вибрировать" in ticket.description
