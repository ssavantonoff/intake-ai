from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.ai.ollama import OllamaProvider
from app.config import PROJECT_ROOT, Settings
from app.database import create_database
from app.routers import auth, chat, health, pages, tickets

APP_DIR = PROJECT_ROOT / "app"


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    settings = application.state.settings
    try:
        async with httpx.AsyncClient(
            base_url=str(settings.ollama_url), timeout=settings.ollama_timeout_seconds, trust_env=False
        ) as client:
            application.state.ai_provider = OllamaProvider(settings, client)
            yield
    finally:
        application.state.engine.dispose()


async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "Некорректные данные запроса."})


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    engine, session_factory = create_database(settings.database_url)
    application = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        lifespan=lifespan,
        exception_handlers={RequestValidationError: invalid_request},
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    application.state.settings = settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.templates = Jinja2Templates(directory=APP_DIR / "templates")

    application.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    application.include_router(pages.router)
    application.include_router(health.router, prefix="/api")
    application.include_router(auth.router, prefix="/api")
    application.include_router(tickets.router, prefix="/api")
    application.include_router(chat.router, prefix="/api")
    return application


app = create_app()
