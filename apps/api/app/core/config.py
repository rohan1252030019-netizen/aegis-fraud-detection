"""
AEGIS - Application Configuration Module
"""
from __future__ import annotations
from functools import lru_cache
from typing import Any
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "aegis_super_secret_jwt_key_development_32chars_min_length_ok"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    APP_NAME: str = "AEGIS"
    APP_VERSION: str = "1.0.0"
    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL: str = "postgresql+asyncpg://aegis:aegis_dev_password@localhost:5432/aegis"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False

    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0
    REDIS_CELERY_DB: int = 1

    SECRET_KEY: str = DEFAULT_SECRET_KEY
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    ALLOWED_ORIGINS: list[str] | str = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # Optional regex for additional allowed origins. Empty means no wildcard.
    ALLOWED_ORIGIN_REGEX: str = ""
    MAX_UPLOAD_SIZE_MB: int = 250
    UPLOAD_DIR: str = "uploads"

    LLM_PROVIDER: str = "none"
    LLM_MODEL: str = "llama3"
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


def validate_runtime_settings(cfg: "Settings") -> None:
    """Refuse to boot a production deployment with development defaults."""
    if not cfg.is_production:
        return

    problems: list[str] = []
    if cfg.SECRET_KEY == DEFAULT_SECRET_KEY or len(cfg.SECRET_KEY) < 32:
        problems.append("SECRET_KEY must be a unique value of at least 32 characters")
    if cfg.DEBUG:
        problems.append("DEBUG must be false in production")
    if not cfg.ALLOWED_ORIGINS:
        problems.append("ALLOWED_ORIGINS must list the trusted UI origins")
    if problems:
        raise RuntimeError(
            "Unsafe production configuration: " + "; ".join(problems)
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
