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
