import base64
import logging
import uuid

from app.db.session import SessionLocal
from app.services.transaction_pipeline import process_job
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="process_transactions",
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 3},
)
def process_transactions_task(self: object, job_id: str, encoded_csv: str) -> None:
    task_id = getattr(getattr(self, "request", None), "id", "unknown")
    logger.info("Processing transaction job %s in Celery task %s", job_id, task_id)
    db = SessionLocal()
    try:
        processed = process_job(db=db, job_id=uuid.UUID(job_id), csv_bytes=base64.b64decode(encoded_csv))
        if not processed:
            raise RuntimeError(f"Transaction processing failed for job {job_id}; see job.error_message and worker logs")
        logger.info("Finished transaction job %s", job_id)
    except Exception:
        logger.exception("Celery task failed while processing transaction job %s", job_id)
        raise
    finally:
        db.close()
