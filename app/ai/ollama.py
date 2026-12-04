import asyncio
from collections.abc import Sequence

import httpx

from app.ai.prompt import OUTPUT_RESERVE, build_messages
from app.ai.provider import AIInvalidResponse, AITimeout, AIUnavailable, ChatTurn, Extraction
from app.config import Settings
from app.schemas.ticket import TicketDraft


class OllamaProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.client = client

    async def extract(
        self, message: str, *, history: Sequence[ChatTurn], draft: TicketDraft
    ) -> Extraction:
        settings = self.settings
        payload = {
            "model": settings.ollama_model,
            "messages": build_messages(
                message, history=history, draft=draft, num_ctx=settings.ollama_num_ctx
            ),
            "think": settings.ollama_think,
            "stream": settings.ollama_stream,
            "options": {
                "temperature": settings.ollama_temperature,
                "num_ctx": settings.ollama_num_ctx,
                "num_predict": OUTPUT_RESERVE,
            },
            "format": Extraction.model_json_schema(),
        }
        try:
            async with asyncio.timeout(settings.ollama_timeout_seconds):
                response = await self.client.post("/api/chat", json=payload)
                response.raise_for_status()
        except (httpx.TimeoutException, TimeoutError):
            raise AITimeout from None
        except httpx.HTTPError:
            raise AIUnavailable from None

        try:
            body = response.json()
            if body.get("done_reason") == "length":
                raise AIInvalidResponse
            return Extraction.model_validate_json(body["message"]["content"])
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AIInvalidResponse from None
