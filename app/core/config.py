from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus, unquote_plus

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def build_database_url(
    user: str,
    password: str,
    host: str,
    port: str | int,
    database: str,
) -> str:
    encoded_user = quote_plus(user)
    encoded_password = quote_plus(password)
    encoded_database = quote_plus(database)
    return f"postgresql+psycopg2://{encoded_user}:{encoded_password}@{host}:{port}/{encoded_database}"


def normalize_database_url(value: str | None) -> str | None:
    if not value:
        return value
    prefix = "postgresql+psycopg2://"
    if not value.startswith(prefix):
        return value

    remainder = value[len(prefix) :]
    if "/" not in remainder or "@" not in remainder:
        return value

    authority, database = remainder.split("/", 1)
    userinfo, hostinfo = authority.rsplit("@", 1)
    if ":" not in userinfo:
        return value

    user, password = userinfo.split(":", 1)
    database_name = database.split("?", 1)[0]
    query = database[len(database_name) :]
    return f"{build_database_url(unquote_plus(user), unquote_plus(password), hostinfo.rsplit(':', 1)[0] if ':' in hostinfo else hostinfo, hostinfo.rsplit(':', 1)[1] if ':' in hostinfo else 5432, unquote_plus(database_name))}{query}"


class Settings(BaseSettings):
    project_name: str = "AI Transaction Processing Pipeline"
    app_env: Literal["development", "docker", "test", "production"] = "development"
    api_v1_prefix: str = ""

    postgres_user: str = "postgres"
    postgres_password: str = "postgres"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "transactions"

    database_url: str | None = Field(default=None, description="PostgreSQL SQLAlchemy URL")
    redis_url: str = Field(..., description="Redis URL")
    gemini_api_key: str = Field(default="", description="Gemini API key; blank enables fallback classification")
    upload_dir: Path = Field(default=Path("uploads"), description="Directory for upload-related runtime files")

    celery_broker_url: str | None = None
    celery_result_backend: str | None = None

    gemini_model: str = "gemini-1.5-flash"
    llm_batch_size: int = Field(default=25, ge=1, le=100)
    llm_max_retries: int = Field(default=3, ge=1, le=5)

    upload_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("database_url", mode="before")
    @classmethod
    def encode_database_url(cls, value: str | None) -> str | None:
        return normalize_database_url(value)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str | None) -> str | None:
        if not value:
            return value
        if not value.startswith("postgresql+psycopg2://"):
            raise ValueError("DATABASE_URL must start with postgresql+psycopg2://")
        try:
            url = make_url(value)
        except ArgumentError as exc:
            raise ValueError(
                "DATABASE_URL is malformed. If the password contains special characters "
                "such as @ : / ? # %, URL-encode them first. Example: @ becomes %40."
            ) from exc
        if not url.username or not url.host or not url.database:
            raise ValueError("DATABASE_URL must include username, host, and database name")
        if "@" in url.host:
            raise ValueError(
                "DATABASE_URL is malformed. The host contains '@', which usually means the password has "
                "an unencoded @ character. Encode @ as %40. Example: shriraj@2004 becomes shriraj%402004."
            )
        return value

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        if not value:
            raise ValueError("REDIS_URL is required")
        if not value.startswith("redis://"):
            raise ValueError("REDIS_URL must start with redis://")
        return value

    @field_validator("upload_dir")
    @classmethod
    def validate_upload_dir(cls, value: Path) -> Path:
        if not str(value).strip():
            raise ValueError("UPLOAD_DIR is required")
        return value

    @model_validator(mode="after")
    def configure_derived_settings(self) -> "Settings":
        if not self.database_url:
            self.database_url = build_database_url(
                user=self.postgres_user,
                password=self.postgres_password,
                host=self.postgres_host,
                port=self.postgres_port,
                database=self.postgres_db,
            )
        if self.celery_broker_url is None:
            self.celery_broker_url = self.redis_url
        if self.celery_result_backend is None:
            self.celery_result_backend = self._redis_db_url(self.redis_url, db=1)
        return self

    @staticmethod
    def _redis_db_url(redis_url: str, db: int) -> str:
        base = redis_url.rsplit("/", 1)[0]
        return f"{base}/{db}"


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors())
        raise RuntimeError(f"Invalid application configuration. Check your .env file. {details}") from exc


settings = get_settings()
