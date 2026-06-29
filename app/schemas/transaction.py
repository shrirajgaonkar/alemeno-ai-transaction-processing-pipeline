import uuid
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: uuid.UUID
    txn_id: str
    date: date | None
    merchant: str
    amount: Decimal
    currency: str
    status: str
    category: str
    account_id: str
    notes: str | None
    is_anomaly: bool
    anomaly_reason: str | None
    llm_category: str | None
    llm_raw_response: str | None
    llm_failed: bool


class CategoryBreakdown(BaseModel):
    category: str
    count: int
    total_amount: Decimal


class JobResultsResponse(BaseModel):
    job_id: uuid.UUID
    cleaned_transactions: list[TransactionResponse]
    anomalies: list[TransactionResponse]
    category_breakdown: list[CategoryBreakdown]
    narrative_summary: dict
