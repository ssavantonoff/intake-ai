import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from app.ai.ollama import OllamaProvider
from app.ai.prompt import MESSAGE_OVERHEAD, OUTPUT_RESERVE, SYSTEM_PROMPT, build_messages
from app.ai.provider import AIInvalidResponse, AITimeout, AIUnavailable, ChatTurn, Extraction
from app.config import Settings
from app.models.enums import MessageRole
from app.schemas.ticket import TicketDraft
from app.services.phone import normalize_phone


@pytest.mark.anyio
async def test_ollama_sends_local_structured_chat_request(test_settings: Settings) -> None:
    recent = ChatTurn(MessageRole.ASSISTANT, "Укажите устройство.")
    latest = "Планшет Север, по срокам не горит"
    expected = {
        "topic": "service",
        "device": {"value": "Планшет Север", "quote": "Планшет Север"},
        "priority": {"value": "low", "quote": "по срокам не горит"},
    }

    def respond(request):
        assert request.method == "POST" and str(request.url) == "http://127.0.0.1:11434/api/chat"
        body = json.loads(request.content)
        assert body["model"] == "qwen3.5:9b-q4_K_M"
        assert body["think"] is False and body["stream"] is False
        assert body["options"] == {"temperature": 0, "num_ctx": 4096, "num_predict": OUTPUT_RESERVE}
        assert body["format"] == Extraction.model_json_schema()
        assert "tools" not in body
        assert body["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
        assert "Copy customer_name and device verbatim into value" in SYSTEM_PROMPT
        assert "По срокам не горит" in SYSTEM_PROMPT and "Нужно починить до завтра" in SYSTEM_PROMPT
        assert "Андрей" in body["messages"][1]["content"]
        assert body["messages"][-2:] == [
            {"role": "assistant", "content": recent.content}, {"role": "user", "content": latest},
        ]
        return httpx.Response(200, json={"message": {"content": json.dumps(expected)}})

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        result = await OllamaProvider(test_settings, client).extract(
            latest, history=[recent], draft=TicketDraft(customer_name="Андрей")
        )
    assert result.device is not None and result.device.value == "Планшет Север"
    assert result.priority is not None and result.priority.value == "low"


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="broken response"),
    httpx.Response(200, json={"message": {"content": "broken JSON"}}),
    httpx.Response(200, json={"message": {"content": '{"topic":"unrecognized"}'}}),
    httpx.Response(200, json={"done_reason": "length", "message": {"content": '{"topic":"service"}'}}),
])
@pytest.mark.anyio
async def test_ollama_rejects_invalid_json_and_schema(response: httpx.Response, test_settings: Settings) -> None:
    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(lambda _request: response)
    ) as client:
        with pytest.raises(AIInvalidResponse):
            await OllamaProvider(test_settings, client).extract("тест", history=[], draft=TicketDraft())


@pytest.mark.parametrize(("result", "expected"), [
    (httpx.ConnectError("could not connect"), AIUnavailable),
    (httpx.Response(404, json={"error": "model not found"}), AIUnavailable),
    (httpx.ReadTimeout("timed out"), AITimeout),
])
@pytest.mark.anyio
async def test_ollama_reports_connect_missing_model_and_timeout(result, expected, test_settings: Settings) -> None:
    def respond(_request):
        if isinstance(result, Exception):
            raise result
        return result

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(expected):
            await OllamaProvider(test_settings, client).extract("тест", history=[], draft=TicketDraft())


@pytest.mark.anyio
async def test_ollama_enforces_absolute_timeout(test_settings: Settings) -> None:
    async def respond(_request):
        await asyncio.sleep(10)

    settings = test_settings.model_copy(update={"ollama_timeout_seconds": 0.02})
    async with httpx.AsyncClient(
        base_url=str(settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(AITimeout):
            await OllamaProvider(settings, client).extract("тест", history=[], draft=TicketDraft())


def test_context_keeps_system_draft_and_recent_turns_within_budget() -> None:
    history = [ChatTurn(MessageRole.USER, "старое сообщение " * 1000)]
    history.append(ChatTurn(MessageRole.ASSISTANT, "Самый недавний вопрос"))
    draft = TicketDraft(customer_name="Андрей", description="Повторяющийся симптом " * 100)
    messages = build_messages("Последний ответ", history=history, draft=draft, num_ctx=4096)
    assert messages[0]["content"] == SYSTEM_PROMPT
    assert "Андрей" in messages[1]["content"] and "симптом" in messages[1]["content"]
    assert messages[-2]["content"] == "Самый недавний вопрос"
    assert messages[-1]["content"] == "Последний ответ"
    payload_size = sum(len(item["content"].encode()) + MESSAGE_OVERHEAD for item in messages)
    assert payload_size + OUTPUT_RESERVE + 64 <= 4096


def test_context_limits_very_large_current_message_and_draft() -> None:
    draft = TicketDraft(customer_name="😀" * 100, device="😀" * 200, description="я" * 5000)
    messages = build_messages("Начало " + "я" * 3900 + " Конец", history=[], draft=draft, num_ctx=4096)
    assert messages[-1]["content"].startswith("Начало")
    assert messages[-1]["content"].endswith("Конец")
    assert sum(len(item["content"].encode()) + MESSAGE_OVERHEAD for item in messages) + OUTPUT_RESERVE + 64 <= 4096


def test_ollama_settings_reject_remote_host_and_streaming() -> None:
    with pytest.raises(ValidationError):
        Settings(ollama_url="https://remote.test")
    with pytest.raises(ValidationError):
        Settings(ollama_stream=True)


@pytest.mark.parametrize("phone", [
    "89001234567", "+79001234567", "9001234567", "+7 (900) 123-45-67",
])
def test_phone_normalizes_requested_formats(phone: str) -> None:
    assert normalize_phone(phone) == "+79001234567"


@pytest.mark.parametrize("phone", [
    "900123456", "+19001234567", "+7 (900 123-45-67", "буквы 89001234567", "0000000000",
])
def test_phone_rejects_invalid_shapes(phone: str) -> None:
    assert normalize_phone(phone) is None
