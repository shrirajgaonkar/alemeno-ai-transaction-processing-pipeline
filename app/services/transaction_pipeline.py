import io
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy.orm import Session

from app.models.enums import JobStatus
from app.models.job import Job
from app.models.job_summary import JobSummary
from app.models.transaction import Transaction
from app.services.llm import ClassificationInput, GeminiClient

logger = logging.getLogger(__name__)

UNCATEGORISED = "Uncategorised"
USD_ANOMALY_MERCHANTS = {"swiggy", "ola", "irctc"}
REQUIRED_COLUMNS = {"merchant", "amount", "currency", "status", "account_id"}


def process_job(db: Session, job_id: uuid.UUID, csv_bytes: bytes) -> bool:
    job = db.get(Job, job_id)
    if job is None:
        logger.error("Job %s not found", job_id)
        return False

    try:
        job.status = JobStatus.processing
        db.commit()

        raw_df = pd.read_csv(io.BytesIO(csv_bytes))
        job.row_count_raw = len(raw_df)
        clean_df = clean_transactions(raw_df)
        job.row_count_clean = len(clean_df)

        apply_anomaly_detection(clean_df)
        apply_llm_categories(clean_df)

        transactions = [_row_to_transaction(job.id, row) for row in clean_df.to_dict(orient="records")]
        db.add_all(transactions)
        db.flush()

        summary_payload = build_summary(clean_df)
        db.add(JobSummary(job_id=job.id, **summary_payload))

        job.status = JobStatus.completed
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = None
        db.commit()
        logger.info("Completed processing job %s", job_id)
        return True
    except Exception as exc:
        db.rollback()
        job = db.get(Job, job_id)
        if job is not None:
            job.status = JobStatus.failed
            job.completed_at = datetime.now(timezone.utc)
            job.error_message = str(exc)
            db.commit()
        logger.exception("Failed processing job %s", job_id)
        return False


def clean_transactions(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        raise ValueError("CSV contains no transaction rows")

    cleaned = df.copy()
    cleaned.columns = [str(column).strip().lower().replace(" ", "_") for column in cleaned.columns]
    missing = REQUIRED_COLUMNS - set(cleaned.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    for column in ["txn_id", "date", "category", "notes"]:
        if column not in cleaned.columns:
            cleaned[column] = None

    cleaned["txn_id"] = cleaned["txn_id"].apply(lambda value: str(uuid.uuid4()) if _is_missing(value) else str(value).strip())
    cleaned["date"] = cleaned["date"].apply(_normalize_date)
    cleaned["merchant"] = cleaned["merchant"].fillna("Unknown").astype(str).str.strip()
    cleaned["amount"] = cleaned["amount"].apply(_normalize_amount)
    cleaned["currency"] = cleaned["currency"].fillna("").astype(str).str.replace("$", "", regex=False).str.strip().str.upper()
    cleaned["status"] = cleaned["status"].fillna("").astype(str).str.strip().str.upper()
    cleaned["account_id"] = cleaned["account_id"].fillna("unknown").astype(str).str.strip()
    cleaned["notes"] = cleaned["notes"].where(cleaned["notes"].notna(), None)
    cleaned["category"] = cleaned["category"].apply(lambda value: UNCATEGORISED if _is_missing(value) else str(value).strip())

    cleaned = cleaned.drop_duplicates()
    cleaned = cleaned[cleaned["amount"].notna()]
    if cleaned.empty:
        raise ValueError("No valid transactions remained after cleaning")
    return cleaned.reset_index(drop=True)


def apply_anomaly_detection(df: pd.DataFrame) -> None:
    account_medians = df.groupby("account_id")["amount"].transform("median")
    reasons: list[str | None] = []

    for _, row in df.iterrows():
        row_reasons: list[str] = []
        median = account_medians.loc[row.name]
        if pd.notna(median) and median > 0 and row["amount"] > 3 * median:
            row_reasons.append("Amount exceeds 3x account median")
        if row["currency"] == "USD" and str(row["merchant"]).strip().lower() in USD_ANOMALY_MERCHANTS:
            row_reasons.append("USD transaction for India-specific merchant")
        reasons.append("; ".join(row_reasons) if row_reasons else None)

    df["anomaly_reason"] = reasons
    df["is_anomaly"] = df["anomaly_reason"].notna()


def apply_llm_categories(df: pd.DataFrame) -> None:
    mask = df["category"].str.lower().eq(UNCATEGORISED.lower())
    pending = df[mask]
    client = GeminiClient()
    inputs = [
        ClassificationInput(
            txn_id=str(row["txn_id"]),
            merchant=str(row["merchant"]),
            amount=str(row["amount"]),
            currency=str(row["currency"]),
            notes=None if _is_missing(row.get("notes")) else str(row.get("notes")),
        )
        for row in pending.to_dict(orient="records")
    ]
    results = client.classify_batches(inputs)

    df["llm_category"] = None
    df["llm_raw_response"] = None
    df["llm_failed"] = False
    for index, row in df[mask].iterrows():
        result = results.get(str(row["txn_id"]))
        if result is None:
            df.at[index, "llm_failed"] = True
            continue
        if result.category:
            df.at[index, "llm_category"] = result.category
            df.at[index, "category"] = result.category
        df.at[index, "llm_raw_response"] = result.raw_response
        df.at[index, "llm_failed"] = result.failed


def build_summary(df: pd.DataFrame) -> dict[str, Any]:
    total_inr = _sum_currency(df, "INR")
    total_usd = _sum_currency(df, "USD")
    merchant_totals = (
        df.groupby("merchant")["amount"]
        .sum()
        .sort_values(ascending=False)
        .head(5)
        .reset_index()
        .to_dict(orient="records")
    )
    top_merchants = [{"merchant": row["merchant"], "total_amount": float(row["amount"])} for row in merchant_totals]
    anomaly_count = int(df["is_anomaly"].sum()) if "is_anomaly" in df else 0
    risk_level = "high" if anomaly_count >= 5 else "medium" if anomaly_count >= 1 else "low"
    narrative = (
        f"Processed {len(df)} cleaned transactions. "
        f"Total spend was INR {total_inr:.2f} and USD {total_usd:.2f}. "
        f"Detected {anomaly_count} anomalous transaction{'s' if anomaly_count != 1 else ''}."
    )
    return {
        "total_spend_inr": Decimal(str(total_inr)),
        "total_spend_usd": Decimal(str(total_usd)),
        "top_merchants": top_merchants,
        "anomaly_count": anomaly_count,
        "narrative": narrative,
        "risk_level": risk_level,
    }


def _row_to_transaction(job_id: uuid.UUID, row: dict[str, Any]) -> Transaction:
    return Transaction(
        job_id=job_id,
        txn_id=str(row["txn_id"]),
        date=row["date"],
        merchant=str(row["merchant"]),
        amount=Decimal(str(row["amount"])),
        currency=str(row["currency"]),
        status=str(row["status"]),
        category=str(row["category"]),
        account_id=str(row["account_id"]),
        notes=None if _is_missing(row.get("notes")) else str(row.get("notes")),
        is_anomaly=bool(row["is_anomaly"]),
        anomaly_reason=row.get("anomaly_reason"),
        llm_category=row.get("llm_category"),
        llm_raw_response=row.get("llm_raw_response"),
        llm_failed=bool(row.get("llm_failed", False)),
    )


def _normalize_date(value: Any) -> Any:
    if _is_missing(value):
        return None
    parsed = pd.to_datetime(value, format="%d-%m-%Y", errors="coerce")
    if pd.isna(parsed):
        parsed = pd.to_datetime(value, format="%Y/%m/%d", errors="coerce")
    if pd.isna(parsed):
        parsed = pd.to_datetime(value, errors="coerce", dayfirst=True)
    return None if pd.isna(parsed) else parsed.date()


def _normalize_amount(value: Any) -> float:
    if _is_missing(value):
        raise ValueError("Amount is required")
    normalized = str(value).replace("$", "").replace(",", "").strip()
    return float(normalized)


def _sum_currency(df: pd.DataFrame, currency: str) -> float:
    return float(df.loc[df["currency"] == currency, "amount"].sum())


def _is_missing(value: Any) -> bool:
    return value is None or pd.isna(value) or str(value).strip() == ""
