from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.ai.provider import AIInvalidResponse, AIRequestRejected, AITimeout, AIUnavailable
from app.schemas.chat import (
    ChatDraftPreview, ChatDraftUpdate, ChatHistory, ChatMessageRequest, ChatReply, ChatRevisionRequest,
)
from app.services.chat import ChatConflict, ChatDraftInvalid, ChatForbidden, ChatService

CHAT_COOKIE = "intake_chat"
CSRF_HEADER = "X-CSRF-Token"
CsrfHeader = Annotated[str | None, Header(alias=CSRF_HEADER)]

router = APIRouter(prefix="/chat")


def _service(request: Request) -> ChatService:
    state = request.app.state
    return ChatService(state.session_factory, state.ai_provider)


def _require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        origin is not None and origin != str(request.base_url).rstrip("/")
    ):
        raise ChatForbidden


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except ChatForbidden:
        raise HTTPException(403, "Запрос не подтверждён. Обновите страницу.") from None
    except ChatDraftInvalid as error:
        headers = {"X-Invalid-Field": error.field} if error.field else None
        raise HTTPException(422, str(error), headers=headers) from None
    except ChatConflict as error:
        raise HTTPException(409, str(error)) from None
    except AITimeout:
        raise HTTPException(504, "Модель не ответила вовремя. Попробуйте ещё раз.") from None
    except AIUnavailable:
        raise HTTPException(503, "Модель сейчас недоступна. Попробуйте позже.") from None
    except AIRequestRejected:
        raise HTTPException(502, "Ollama отклонила запрос. Проверьте конфигурацию модели.") from None
    except AIInvalidResponse:
        raise HTTPException(502, "Модель вернула некорректный ответ. Попробуйте ещё раз.") from None
    except SQLAlchemyError:
        raise HTTPException(503, "Не удалось сохранить или загрузить диалог. Попробуйте позже.") from None


@router.get("/history")
def chat_history(request: Request, response: Response) -> ChatHistory:
    with _http_errors():
        history, issued = _service(request).history(request.cookies.get(CHAT_COOKIE))
    response.headers["Cache-Control"] = "no-store"
    if issued is not None:
        response.set_cookie(
            CHAT_COOKIE,
            issued,
            secure=request.app.state.settings.session_cookie_secure,
            httponly=True,
            samesite="lax",
        )
    return history


@router.post("/message")
async def chat_message(
    data: ChatMessageRequest, request: Request, response: Response, csrf_token: CsrfHeader = None
) -> ChatReply:
    with _http_errors():
        _require_same_origin(request)
        reply = await _service(request).send(request.cookies.get(CHAT_COOKIE), csrf_token, data.message)
    response.headers["Cache-Control"] = "no-store"
    return reply


@router.patch("/draft")
def chat_draft(
    data: ChatDraftUpdate, request: Request, response: Response, csrf_token: CsrfHeader = None,
) -> ChatDraftPreview:
    with _http_errors():
        _require_same_origin(request)
        preview = _service(request).edit_draft(
            request.cookies.get(CHAT_COOKIE), csrf_token, data.revision, data.fields,
        )
    response.headers["Cache-Control"] = "no-store"
    return preview


@router.post("/confirm")
def chat_confirm(
    data: ChatRevisionRequest, request: Request, response: Response, csrf_token: CsrfHeader = None,
) -> ChatReply:
    with _http_errors():
        _require_same_origin(request)
        reply = _service(request).confirm(request.cookies.get(CHAT_COOKIE), csrf_token, data.revision)
    response.headers["Cache-Control"] = "no-store"
    return reply


@router.post("/cancel")
def chat_cancel(
    data: ChatRevisionRequest, request: Request, response: Response, csrf_token: CsrfHeader = None,
) -> ChatDraftPreview:
    with _http_errors():
        _require_same_origin(request)
        preview = _service(request).cancel_processing(
            request.cookies.get(CHAT_COOKIE), csrf_token, data.revision,
        )
    response.headers["Cache-Control"] = "no-store"
    return preview


@router.post("/reset")
def chat_reset(request: Request, response: Response, csrf_token: CsrfHeader = None) -> ChatHistory:
    with _http_errors():
        _require_same_origin(request)
        history = _service(request).reset(request.cookies.get(CHAT_COOKIE), csrf_token)
    response.headers["Cache-Control"] = "no-store"
    return history
