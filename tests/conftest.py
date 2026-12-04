import re
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Base, create_database
from app.main import create_app
from app.models import Conversation
from app.repositories.users import UserRepository
from app.routers.auth import CSRF_HEADER
from app.security import hash_password


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_name="Intake AI",
        app_env="test",
        app_debug=False,
        database_url=f"sqlite:///{tmp_path / 'intake-test.db'}",
        session_cookie_secure=False,
    )


@pytest.fixture
def application(test_settings: Settings) -> FastAPI:
    return create_app(test_settings)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(application: FastAPI) -> AsyncIterator[AsyncClient]:
    Base.metadata.create_all(application.state.engine)
    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as test_client:
            yield test_client


@pytest.fixture
async def employee(client: AsyncClient, application: FastAPI) -> dict[str, str]:
    credentials = {"username": "test-operator", "password": "synthetic-test-password"}
    with application.state.session_factory.begin() as session:
        UserRepository(session).create(
            username=credentials["username"], password_hash=hash_password(credentials["password"])
        )
    return credentials


@pytest.fixture
async def login_csrf(client: AsyncClient) -> str:
    response = await client.get("/login")
    assert response.status_code == 200
    found = re.search(r'data-csrf-token="([A-Za-z0-9_-]+)"', response.text)
    assert found is not None
    return found[1]


@pytest.fixture
async def employee_csrf(client: AsyncClient, employee: dict[str, str], login_csrf: str) -> str:
    response = await client.post("/api/auth/login", json=employee, headers={CSRF_HEADER: login_csrf})
    assert response.status_code == 200
    return response.json()["csrf_token"]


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
