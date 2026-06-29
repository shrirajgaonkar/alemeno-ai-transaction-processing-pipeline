import base64
import logging
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.enums import JobStatus
from app.models.job import Job
from app.models.transaction import Transaction
from app.schemas.job import JobResponse, JobStatusResponse, JobUploadResponse
from app.schemas.transaction import CategoryBreakdown, JobResultsResponse, TransactionResponse
from app.utils.csv_validation import validate_csv_upload
from app.workers.tasks import process_transactions_task

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


@router.post("/upload", response_model=JobUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_job(file: UploadFile, db: Session = Depends(get_db)) -> JobUploadResponse:
    content = await validate_csv_upload(file)

    job = Job(filename=file.filename or "transactions.csv", status=JobStatus.pending)
    db.add(job)
    db.commit()
    db.refresh(job)

    encoded_csv = base64.b64encode(content).decode("ascii")
    try:
        process_transactions_task.delay(str(job.id), encoded_csv)
    except Exception as exc:
        logger.exception("Failed to enqueue processing task for job %s", job.id)
        job.status = JobStatus.failed
        job.error_message = "Failed to enqueue background processing task"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Background processing is unavailable",
        ) from exc
    return JobUploadResponse(job_id=job.id, status=job.status)


@router.get("", response_model=list[JobResponse])
def list_jobs(
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> list[Job]:
    statement = select(Job).order_by(Job.created_at.desc())
    if status_filter is not None:
        statement = statement.where(Job.status == status_filter)
    return list(db.scalars(statement).all())


@router.get("/{job_id}/status", response_model=JobStatusResponse)
def get_job_status(job_id: uuid.UUID, db: Session = Depends(get_db)) -> Job:
    job = db.scalar(select(Job).options(selectinload(Job.summary)).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.get("/{job_id}/results", response_model=JobResultsResponse)
def get_job_results(job_id: uuid.UUID, db: Session = Depends(get_db)) -> JobResultsResponse:
    job = db.scalar(select(Job).options(selectinload(Job.summary)).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status != JobStatus.completed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job is {job.status}; results are not ready")

    transactions = list(db.scalars(select(Transaction).where(Transaction.job_id == job_id).order_by(Transaction.id)).all())
    anomalies = [transaction for transaction in transactions if transaction.is_anomaly]

    rows = db.execute(
        select(
            Transaction.category,
            func.count(Transaction.id),
            func.coalesce(func.sum(Transaction.amount), 0),
        )
        .where(Transaction.job_id == job_id)
        .group_by(Transaction.category)
        .order_by(Transaction.category)
    ).all()
    category_breakdown = [
        CategoryBreakdown(category=row[0], count=row[1], total_amount=Decimal(row[2])) for row in rows
    ]

    summary = job.summary
    narrative_summary = {
        "total_spend_inr": str(summary.total_spend_inr) if summary else "0",
        "total_spend_usd": str(summary.total_spend_usd) if summary else "0",
        "top_merchants": summary.top_merchants if summary else [],
        "anomaly_count": summary.anomaly_count if summary else 0,
        "narrative": summary.narrative if summary else "",
        "risk_level": summary.risk_level if summary else "low",
    }

    return JobResultsResponse(
        job_id=job_id,
        cleaned_transactions=[TransactionResponse.model_validate(transaction) for transaction in transactions],
        anomalies=[TransactionResponse.model_validate(transaction) for transaction in anomalies],
        category_breakdown=category_breakdown,
        narrative_summary=narrative_summary,
    )
