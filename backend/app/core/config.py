from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "BorderPay"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    SECRET_KEY: str = "dev-secret-key-change-in-production-32chars-min"
    # Base64 urlsafe 32-byte key for Fernet encryption of bank account fields
    FIELD_ENCRYPTION_KEY: str = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="

    ORG_DEFAULT_BASE_CURRENCY: str = "INR"
    SUPPORTED_PAYOUT_CURRENCIES: tuple[str, ...] = ("EUR", "GBP", "USD")

    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    DATABASE_URL: str = "sqlite+pysqlite:///./borderpay_dev.db"

    USE_CELERY: bool = False
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    LOCAL_STORAGE_DIR: str = "./local_storage"
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET_NAME: str = "borderpay-invoices"
    S3_REGION: str = "us-east-1"

    EXTRACTION_PROVIDER: Literal["mock", "gemini", "openai"] = "mock"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"

    WISE_API_TOKEN: str = ""
    WISE_BASE_URL: str = "https://api.sandbox.transferwise.tech"
    WISE_PROFILE_ID: str = ""
    WISE_WEBHOOK_SECRET: str = "wise-sandbox-webhook-secret"
    MOCK_WEBHOOK_SECRET: str = "mock-provider-webhook-secret"

    APPROVAL_EXPIRY_MINUTES: int = 15
    QUOTE_EXPIRY_MINUTES: int = 10
    MAX_OUTBOX_ATTEMPTS: int = 5
    EXTRACTION_CONFIDENCE_THRESHOLD: float = 0.85

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
