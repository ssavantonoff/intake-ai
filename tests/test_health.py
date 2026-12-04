from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


def test_create_app_creates_independent_instances(test_settings: Settings) -> None:
    first = create_app(test_settings)
    second = create_app(test_settings)

    assert isinstance(first, FastAPI)
    assert first.title == test_settings.app_name
    assert first is not second
    assert first.state.engine is not second.state.engine


@pytest.mark.anyio
async def test_health_checks_database(client: AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


@pytest.mark.anyio
async def test_health_returns_503_when_database_cannot_be_opened(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    missing_database = tmp_path / "missing-directory" / "intake.db"
    settings = test_settings.model_copy(
        update={"database_url": f"sqlite:///{missing_database}", "app_debug": True}
    )

    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
