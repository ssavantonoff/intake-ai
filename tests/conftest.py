from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import create_database
from app.main import create_app
from app.models import Conversation


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_name="Intake AI",
        app_env="test",
        app_debug=False,
        database_url=f"sqlite:///{tmp_path / 'intake-test.db'}",
    )


@pytest.fixture
def application(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(application: FastAPI) -> AsyncIterator[AsyncClient]:
    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as test_client:
            yield test_client


@pytest.fixture
def data_session(test_settings: Settings) -> Iterator[Session]:
    engine, session_factory = create_database(test_settings.database_url)
    try:
        Conversation.metadata.create_all(engine)
        with session_factory() as session:
            yield session
    finally:
        engine.dispose()


@pytest.fixture
def ticket_fields() -> dict[str, str]:
    return {
        "customer_name": "Тестовый клиент",
        "phone": "000-000",
        "device": "Ноутбук",
        "description": "Устройство не включается",
        "category": "diagnostics",
    }
