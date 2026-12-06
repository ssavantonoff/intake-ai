from pathlib import Path

from pydantic import AnyHttpUrl, Field, field_validator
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
    ollama_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:11434")
    ollama_model: str = "qwen3.5:9b-q4_K_M"
    ollama_think: bool = False
    ollama_stream: bool = False
    ollama_temperature: float = Field(default=0, ge=0)
    ollama_num_ctx: int = Field(default=4096, ge=4096)
    ollama_timeout_seconds: float = Field(default=30, gt=0)

    @field_validator("ollama_url")
    @classmethod
    def require_local_ollama(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            url.host not in {"localhost", "127.0.0.1", "[::1]"}
            or url.username is not None
            or url.password is not None
            or url.path not in {None, "/"}
            or url.query is not None
            or url.fragment is not None
        ):
            raise ValueError("Укажите локальный адрес Ollama без пути и параметров")
        return url

    @field_validator("ollama_stream")
    @classmethod
    def require_structured_response(cls, stream: bool) -> bool:
        if stream:
            raise ValueError("Для структурированного ответа Ollama требуется stream=false")
        return stream
