import logging
from pathlib import Path

import psycopg2
import redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, settings

logger = logging.getLogger(__name__)


class StartupCheckError(RuntimeError):
    pass


def _postgres_error_hint(exc: SQLAlchemyError) -> str:
    original = getattr(exc, "orig", None)
    message = str(original or exc)
    lower_message = message.lower()

    if isinstance(original, psycopg2.OperationalError) and "password authentication failed" in lower_message:
        return (
            "PostgreSQL authentication failed. Check POSTGRES_USER, POSTGRES_PASSWORD, and DATABASE_URL in .env. "
            "The DATABASE_URL username/password must match your local PostgreSQL server."
        )
    if "database" in lower_message and "does not exist" in lower_message:
        return "PostgreSQL database does not exist. Create the 'transactions' database or update DATABASE_URL in .env."
    if "connection refused" in lower_message or "could not connect" in lower_message:
        return "PostgreSQL is not accepting connections. Start PostgreSQL and confirm it is listening on the configured host and port."
    return "PostgreSQL connection failed. Check DATABASE_URL in .env and confirm the local server is reachable."


def _safe_database_url(database_url: str) -> str:
    try:
        return make_url(database_url).render_as_string(hide_password=True)
    except Exception:
        return "<invalid DATABASE_URL>"


def verify_postgres_connection(config: Settings = settings) -> None:
    try:
        engine = create_engine(config.database_url, pool_pre_ping=True)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        engine.dispose()
        logger.info("PostgreSQL connection verified")
    except SQLAlchemyError as exc:
        hint = _postgres_error_hint(exc)
        message = (
            f"{hint} "
            f"APP_ENV={config.app_env}, DATABASE_URL={_safe_database_url(config.database_url)}. "
            "Database connectivity is controlled only by DATABASE_URL. "
            "For local development, make sure PostgreSQL is running, the 'transactions' database exists, "
            "and DATABASE_URL points to your local server. "
            "For Docker, run 'docker compose up --build' so Compose creates PostgreSQL and injects the container DATABASE_URL."
        )
        logger.error(message)
        raise StartupCheckError(message) from exc


def verify_redis_connection(config: Settings = settings) -> None:
    try:
        client = redis.Redis.from_url(config.redis_url, socket_connect_timeout=3, socket_timeout=3)
        client.ping()
        logger.info("Redis connection verified")
    except redis.RedisError as exc:
        message = (
            "Redis is unavailable. "
            f"APP_ENV={config.app_env}, REDIS_URL={config.redis_url}. "
            "For local development, make sure Redis is running on localhost:6379 or in WSL. "
            "For Docker, run 'docker compose up --build'."
        )
        logger.error(message)
        raise StartupCheckError(message) from exc


def run_startup_checks(config: Settings = settings) -> None:
    ensure_upload_directory(config)
    verify_postgres_connection(config)
    verify_redis_connection(config)


def ensure_upload_directory(config: Settings = settings) -> None:
    try:
        Path(config.upload_dir).mkdir(parents=True, exist_ok=True)
        logger.info("Upload directory verified at %s", config.upload_dir)
    except OSError as exc:
        message = f"Upload directory is not writable or cannot be created: {config.upload_dir}"
        logger.error(message)
        raise StartupCheckError(message) from exc
