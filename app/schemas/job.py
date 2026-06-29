import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.models.enums import JobStatus


class JobSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: uuid.UUID
    total_spend_inr: Decimal
    total_spend_usd: Decimal
    top_merchants: list[dict]
    anomaly_count: int
    narrative: str
    risk_level: str


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    status: JobStatus
    row_count_raw: int
    row_count_clean: int
    created_at: datetime
    completed_at: datetime | None = None
    error_message: str | None = None


class JobUploadResponse(BaseModel):
    job_id: uuid.UUID
    status: JobStatus


class JobStatusResponse(JobResponse):
    summary: JobSummaryResponse | None = None
