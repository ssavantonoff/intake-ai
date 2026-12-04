from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import event, text

from app.config import PROJECT_ROOT, Settings
from app.database import create_database


@pytest.mark.anyio
async def test_database_uses_temporary_file_with_foreign_keys(
    application: FastAPI,
    client: AsyncClient,
    tmp_path: Path,
) -> None:
    with application.state.session_factory() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        assert session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1

    assert (tmp_path / "intake-test.db").is_file()
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert application.state.engine.pool.checkedout() == 0


def test_relative_database_path_resolves_from_project_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    engine, _ = create_database("sqlite:///data/path-test.db")
    try:
        assert engine.url.database == str(PROJECT_ROOT / "data" / "path-test.db")
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_lifespan_disposes_engine_on_shutdown(application: FastAPI) -> None:
    disposed = []
    event.listen(application.state.engine, "engine_disposed", disposed.append)

    async with application.router.lifespan_context(application):
        assert not disposed

    assert disposed == [application.state.engine]


def test_environment_variables_override_dotenv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('APP_NAME="Тестовый Intake AI"\nAPP_ENV=local\n', encoding="utf-8")
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.setenv("APP_ENV", "test")

    settings = Settings(_env_file=env_file)

    assert settings.app_name == "Тестовый Intake AI"
    assert settings.app_env == "test"
