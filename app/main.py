from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.startup import (
    StartupCheckError,
    ensure_upload_directory,
    run_startup_checks,
    verify_postgres_connection,
    verify_redis_connection,
)

configure_logging()

app = FastAPI(
    title=settings.project_name,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.on_event("startup")
def startup_checks() -> None:
    run_startup_checks(settings)


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    try:
        ensure_upload_directory(settings)
        verify_postgres_connection(settings)
        verify_redis_connection(settings)
    except StartupCheckError as exc:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return {"database": "ok", "redis": "ok", "api": "ok"}
