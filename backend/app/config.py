from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "盲评协作平台"
    app_env: str = "development"
    database_url: str = "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/blind_review"
    jwt_secret: str = "dev-only-change-me-blind-review"
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = 720
    password_pepper: str = "blind-review-demo-pepper"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    seed_on_startup: bool = True

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
