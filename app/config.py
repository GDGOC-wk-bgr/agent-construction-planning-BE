from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        env_prefix="CP_",
        extra="ignore",
    )

    app_name: str = "Construction Planning API"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/tendermate_be"
    database_echo: bool = False
    secret_key: str = "dev-only-change-me-in-production-32bytes"
    access_token_expire_minutes: int = 480
    llm_base_url: str = "https://je.jerouter.web.id/v1"
    llm_api_key: str = ""
    llm_model: str = "auto"
    llm_timeout_seconds: float = 30.0
