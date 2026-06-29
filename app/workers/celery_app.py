import logging

from celery import Celery
from celery.signals import setup_logging, task_failure, task_postrun, task_prerun, worker_init, worker_ready

from app.core.config import settings
from app.core.logging import configure_logging
from app.core.startup import run_startup_checks

configure_logging()
logger = logging.getLogger(__name__)

celery_app = Celery(
    "ai_transaction_processing_pipeline",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)

# Allows `celery -A app.workers.celery_app worker ...` to discover the Celery app.
app = celery_app


@setup_logging.connect
def configure_celery_logging(**_: object) -> None:
    configure_logging()


@worker_init.connect
def verify_worker_dependencies(**_: object) -> None:
    logger.info("Starting Celery worker with broker %s", settings.celery_broker_url)
    run_startup_checks(settings)


@worker_ready.connect
def log_worker_ready(**_: object) -> None:
    logger.info("Celery worker is ready")


@task_prerun.connect
def log_task_started(task_id: str, task: object, **_: object) -> None:
    task_name = getattr(task, "name", "unknown")
    logger.info("Celery task started: name=%s id=%s", task_name, task_id)


@task_postrun.connect
def log_task_finished(task_id: str, task: object, state: str, **_: object) -> None:
    task_name = getattr(task, "name", "unknown")
    logger.info("Celery task finished: name=%s id=%s state=%s", task_name, task_id, state)


@task_failure.connect
def log_task_failed(task_id: str, exception: BaseException, traceback: object, einfo: object, sender: object, **_: object) -> None:
    task_name = getattr(sender, "name", "unknown")
    logger.error(
        "Celery task failed: name=%s id=%s error=%s traceback=%s",
        task_name,
        task_id,
        exception,
        einfo,
    )
