import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from app.ai.ollama import A2_GENERATION_SCHEMA, OLLAMA_GENERATION_SCHEMA, OllamaProvider
from app.ai.prompt import A2_PROMPT, MESSAGE_OVERHEAD, OUTPUT_RESERVE, SYSTEM_PROMPT, build_messages
from app.ai.provider import AIInvalidResponse, AIRequestRejected, AITimeout, AIUnavailable, ChatTurn, Extraction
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
        assert body["format"] == OLLAMA_GENERATION_SCHEMA
        assert "tools" not in body
        assert body["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
        assert "Copy customer_name and device verbatim into value" in SYSTEM_PROMPT
        assert '{"value":"text","quote":"exact client text","correction":false}' in SYSTEM_PROMPT
        assert '{"quote":"exact symptoms and circumstances","correction":false}' in SYSTEM_PROMPT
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


def test_prompt_example_has_exact_evidence_for_damage_and_symptom() -> None:
    example = "Вчера уронил айфон 13, теперь экран полосит. Нужно починить до завтра"
    output = Extraction.model_validate_json(SYSTEM_PROMPT.split("\nExample output: ")[1])
    assert f"«{example}»" in SYSTEM_PROMPT
    assert output.model_fields_set == {"topic", "device", "description", "category", "priority"}
    assert output.topic == "service"
    assert output.device is not None and output.device.value == "айфон 13"
    assert output.description is not None
    assert output.description.quote == "Вчера уронил айфон 13, теперь экран полосит"
    assert output.category is not None and output.category.value == "repair"
    assert output.priority is not None and output.priority.value == "high"
    for part in (output.device, output.description, output.category, output.priority):
        assert part.quote in example and not part.correction


def test_generation_schema_has_plain_types_and_covers_extraction_fields() -> None:
    schema = A2_GENERATION_SCHEMA
    serialized = json.dumps(schema)
    for unsupported in ("$defs", "$ref", "anyOf", "minLength", "maxLength", "default"):
        assert f'"{unsupported}"' not in serialized
    assert set(schema["properties"]) == set(Extraction.model_fields)
    assert schema["required"] == ["topic"]
    assert schema["properties"]["withdrawals"] == {
        "type": "object", "additionalProperties": False,
        "properties": {
            name: {"type": "string"} for name in ("customer_name", "phone", "device", "description", "category")
        },
    }
    assert OLLAMA_GENERATION_SCHEMA["properties"] == {
        field: shape for field, shape in schema["properties"].items() if field != "withdrawals"
    }
    assert set(schema["properties"]["description"]["properties"]) == {"quote", "correction"}
    for field in ("customer_name", "phone", "device", "category", "priority"):
        assert set(schema["properties"][field]["properties"]) == {"quote", "correction", "value"}
        assert schema["properties"][field]["required"] == ["quote", "value"]


def grammar_error() -> httpx.Response:
    return httpx.Response(400, json={"error": json.dumps({
        "error": {"message": "Failed to initialize samplers: failed to parse grammar"}
    })})


@pytest.mark.parametrize(("fallback", "empty_quote"), [(False, ""), (True, None)])
@pytest.mark.anyio
async def test_ollama_normalizes_empty_qwen_fields(
    fallback: bool, empty_quote: str | None, test_settings: Settings
) -> None:
    def respond(request):
        if fallback and json.loads(request.content)["format"] != "json":
            return grammar_error()
        fields = {
            "topic": "service",
            "customer_name": {"quote": empty_quote, "value": ""},
            "phone": {"quote": empty_quote, "value": ""},
            "device": {"quote": "айфон 13", "value": "айфон 13"},
            "description": {"quote": "Вчера уронил айфон 13, теперь экран полосит"},
            "category": {"quote": "уронил айфон 13", "value": "repair"},
            "priority": {"quote": "Нужно починить до завтра", "value": "high"},
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(fields)}})

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        result = await OllamaProvider(test_settings, client).extract(
            "Вчера уронил айфон 13, теперь экран полосит. Нужно починить до завтра",
            history=[], draft=TicketDraft(),
        )

    assert result.model_fields_set == {"topic", "device", "description", "category", "priority"}
    assert result.device is not None and result.device.value == "айфон 13"
    assert result.description is not None and "экран полосит" in result.description.quote
    assert result.category is not None and result.category.value == "repair"
    assert result.priority is not None and result.priority.value == "high"
    assert not result.phone_correction_pending


@pytest.mark.parametrize("fields", [
    {"phone": {"quote": None, "value": "+79000000001"}},
    {"phone": {"quote": "", "value": 0}},
    {"phone": {"quote": None, "value": 0, "correction": True}},
    {"phone": {"quote": None, "value": "x" * 33, "correction": True}},
    {"phone": {"quote": "", "value": "", "correction": False, "unexpected": ""}},
    {"customer_name": {"quote": "", "value": "", "correction": True}},
    {"description": {"quote": "", "value": ""}},
    {"unknown_field": {"quote": "", "value": ""}},
])
def test_extraction_rejects_malformed_fields_with_empty_parts(fields: dict) -> None:
    with pytest.raises(ValidationError):
        Extraction.model_validate_json(json.dumps({"topic": "service", **fields}))


@pytest.mark.parametrize("invalid_fields", [
    {"category": {"quote": "сломан", "value": "unexpected"}},
    {"description": {"quote": "x" * 4001}},
    {"customer_name": {"quote": None, "value": "Андрей"}, "priority": ["high"]},
    {"phone": {"quote": None, "value": "x" * 33, "correction": True}},
])
def test_model_output_keeps_valid_fields_when_other_fields_fail(invalid_fields: dict) -> None:
    output = Extraction.from_model_output({
        "topic": "service", "device": {"quote": "телевизор", "value": "телевизор"}, **invalid_fields,
    })

    assert output.model_fields_set == {"topic", "device"}
    assert output.device is not None and output.device.value == "телевизор"
    assert output.phone_correction_pending is ("phone" in invalid_fields)


@pytest.mark.anyio
async def test_ollama_retries_only_rejected_format_with_plain_json(test_settings: Settings) -> None:
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return grammar_error()
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "topic": "service", "device": {"value": "айфон 13", "quote": "айфон 13"},
        })}})

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        result = await OllamaProvider(test_settings, client).extract(
            "Вчера уронил айфон 13", history=[], draft=TicketDraft()
        )

    assert len(requests) == 2
    assert requests[0]["format"] == OLLAMA_GENERATION_SCHEMA
    assert requests[1] == {**requests[0], "format": "json"}
    assert result.device is not None and result.device.value == "айфон 13"


@pytest.mark.parametrize("content", [
    "not JSON",
    json.dumps({"topic": "service", "unexpected": "value"}),
    json.dumps({"topic": "unknown", "description": {"quote": "экран сломан"}}),
    '{"topic":"service","phone":{"quote":"телефон","value":NaN},"description":{"quote":"экран сломан"}}',
])
@pytest.mark.anyio
async def test_ollama_validates_fallback_response(content: str, test_settings: Settings) -> None:
    def respond(request):
        if json.loads(request.content)["format"] != "json":
            return grammar_error()
        return httpx.Response(200, json={"message": {"content": content}})

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(AIInvalidResponse):
            await OllamaProvider(test_settings, client).extract("тест", history=[], draft=TicketDraft())


@pytest.mark.parametrize(("rejects_schema", "expected_formats"), [
    (False, [OLLAMA_GENERATION_SCHEMA]), (True, [OLLAMA_GENERATION_SCHEMA, "json"]),
])
@pytest.mark.anyio
async def test_request_rejection_remains_distinct_from_unavailability(
    rejects_schema: bool, expected_formats: list, test_settings: Settings
) -> None:
    formats = []

    def respond(request):
        formats.append(json.loads(request.content)["format"])
        if rejects_schema:
            return grammar_error()
        return httpx.Response(400, json={"error": "invalid context options"})

    async with httpx.AsyncClient(
        base_url=str(test_settings.ollama_url), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(AIRequestRejected):
            await OllamaProvider(test_settings, client).extract("тест", history=[], draft=TicketDraft())

    assert formats == expected_formats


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


def test_a2_withdrawal_example_is_valid_without_a_replacement():
    example = A2_PROMPT.split("-> ", 1)[1].split(". Never", 1)[0]
    result = Extraction.model_validate_json(example)
    assert result.topic == "service"
    assert result.phone is None
    assert result.withdrawals == {"phone": "Старый номер телефона больше не используйте"}
