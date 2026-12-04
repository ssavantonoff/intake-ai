from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import PROJECT_ROOT, Settings
from app.database import create_database
from app.routers import health, pages

APP_DIR = PROJECT_ROOT / "app"


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        application.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    engine, session_factory = create_database(settings.database_url)
    application = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.templates = Jinja2Templates(directory=APP_DIR / "templates")

    application.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    application.include_router(pages.router)
    application.include_router(health.router, prefix="/api")
    return application


app = create_app()
