import asyncio
import json
from collections.abc import Sequence

import httpx

from app.ai.prompt import A2_PROMPT, OUTPUT_RESERVE, SYSTEM_PROMPT, build_messages
from app.ai.provider import AIInvalidResponse, AIRequestRejected, AITimeout, AIUnavailable, ChatTurn, Extraction, WITHDRAWAL_FIELDS
from app.config import Settings
from app.schemas.ticket import TicketDraft


def _evidence_schema(*, has_value: bool) -> dict:
    properties = {"quote": {"type": "string"}, "correction": {"type": "boolean"}}
    required = ["quote"]
    if has_value:
        properties["value"] = {"type": "string"}
        required.append("value")
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


# The sampler only needs the shape. Extraction validates the semantic and length constraints.
OLLAMA_GENERATION_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "customer_name": _evidence_schema(has_value=True),
        "phone": _evidence_schema(has_value=True),
        "device": _evidence_schema(has_value=True),
        "description": _evidence_schema(has_value=False),
        "category": _evidence_schema(has_value=True),
        "priority": _evidence_schema(has_value=True),
    },
    "required": ["topic"],
    "additionalProperties": False,
}


A2_GENERATION_SCHEMA = {
    **OLLAMA_GENERATION_SCHEMA,
    "properties": {
        **OLLAMA_GENERATION_SCHEMA["properties"],
        "withdrawals": {
            "type": "object",
            "properties": {field: {"type": "string"} for field in WITHDRAWAL_FIELDS},
            "additionalProperties": False,
        },
    },
}


def build_chat_payload(
    settings: Settings, message: str, *, history: Sequence[ChatTurn], draft: TicketDraft,
    system_prompt: str = SYSTEM_PROMPT,
) -> dict:
    return {
        "model": settings.ollama_model,
        "messages": build_messages(message, history=history, draft=draft, num_ctx=settings.ollama_num_ctx,
                                   system_prompt=system_prompt),
        "think": settings.ollama_think,
        "stream": settings.ollama_stream,
        "options": {
            "temperature": settings.ollama_temperature,
            "num_ctx": settings.ollama_num_ctx,
            "num_predict": OUTPUT_RESERVE,
        },
        "format": A2_GENERATION_SCHEMA if system_prompt == A2_PROMPT else OLLAMA_GENERATION_SCHEMA,
    }


def _generation_format_rejected(response: httpx.Response) -> bool:
    if response.status_code not in (400, 422):
        return False
    error = response.text.casefold()
    return any(indicator in error for indicator in (
        "failed to parse grammar",
        "failed to convert schema",
        "failed to parse json schema",
        "invalid json schema",
        "invalid format",
    ))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


class OllamaProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.client = client

    async def extract(
        self, message: str, *, history: Sequence[ChatTurn], draft: TicketDraft
    ) -> Extraction:
        payload = build_chat_payload(self.settings, message, history=history, draft=draft, system_prompt=A2_PROMPT)
        try:
            async with asyncio.timeout(self.settings.ollama_timeout_seconds):
                response = await self.client.post("/api/chat", json=payload)
                if _generation_format_rejected(response):
                    response = await self.client.post("/api/chat", json={**payload, "format": "json"})
                response.raise_for_status()
        except (httpx.TimeoutException, TimeoutError):
            raise AITimeout from None
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            if 400 <= status < 500 and status not in (404, 429):
                raise AIRequestRejected from None
            raise AIUnavailable from None
        except httpx.RequestError:
            raise AIUnavailable from None

        try:
            body = response.json()
            if body.get("done_reason") == "length":
                raise AIInvalidResponse
            decoded = json.loads(body["message"]["content"], parse_constant=_reject_json_constant)
            return Extraction.from_model_output(decoded)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AIInvalidResponse from None
