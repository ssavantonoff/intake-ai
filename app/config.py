from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Intake AI"
    app_env: str = "local"
    app_debug: bool = False
    database_url: str = "sqlite:///data/intake.db"
    session_cookie_secure: bool = False
