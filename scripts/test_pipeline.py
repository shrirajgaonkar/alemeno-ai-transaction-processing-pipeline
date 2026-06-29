from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests import Response
from requests.exceptions import ConnectionError, RequestException, Timeout

CSV_PATH = Path(r"D:\transactions.csv")
API_BASE_URL = "http://localhost:8000"
POLL_INTERVAL_SECONDS = 2
POLL_TIMEOUT_SECONDS = 300

REQUIRED_COLUMNS = [
    "txn_id",
    "date",
    "merchant",
    "amount",
    "currency",
    "status",
    "category",
    "account_id",
    "notes",
]


class PipelineTestError(RuntimeError):
    pass


def main() -> int:
    try:
        validate_csv(CSV_PATH)
        job_id = upload_csv(CSV_PATH)
        status_payload = poll_until_finished(job_id)
        if status_payload.get("status") != "completed":
            raise PipelineTestError(
                f"Processing failed for job {job_id}: {status_payload.get('error_message') or status_payload}"
            )
        results = fetch_results(job_id)
        print_results(results)
        return 0
    except PipelineTestError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted while waiting for pipeline results.", file=sys.stderr)
        return 130


def validate_csv(path: Path) -> None:
    if not path.exists():
        raise PipelineTestError(f"CSV file not found: {path}")
    if not path.is_file():
        raise PipelineTestError(f"CSV path is not a file: {path}")

    try:
        df = pd.read_csv(path)
    except Exception as exc:
        raise PipelineTestError(f"Invalid CSV format in {path}: {exc}") from exc

    normalized_columns = {str(column).strip().lower() for column in df.columns}
    missing = [column for column in REQUIRED_COLUMNS if column not in normalized_columns]
    if missing:
        raise PipelineTestError(f"CSV is missing required columns: {', '.join(missing)}")
    if df.empty:
        raise PipelineTestError("CSV contains headers but no transaction rows")

    print(f"CSV schema OK: {path} ({len(df)} rows)")


def upload_csv(path: Path) -> str:
    url = f"{API_BASE_URL}/jobs/upload"
    try:
        with path.open("rb") as file_handle:
            response = requests.post(url, files={"file": (path.name, file_handle, "text/csv")}, timeout=30)
    except (ConnectionError, Timeout) as exc:
        raise PipelineTestError(
            f"API unavailable at {API_BASE_URL}. Start it with: uvicorn app.main:app --reload"
        ) from exc
    except RequestException as exc:
        raise PipelineTestError(f"Failed to upload CSV: {exc}") from exc

    payload = parse_response(response, "upload CSV")
    job_id = payload.get("job_id")
    if not job_id:
        raise PipelineTestError(f"Upload response did not include job_id: {payload}")

    print(f"Uploaded CSV. job_id={job_id}")
    return str(job_id)


def poll_until_finished(job_id: str) -> dict[str, Any]:
    url = f"{API_BASE_URL}/jobs/{job_id}/status"
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS

    while time.monotonic() < deadline:
        try:
            response = requests.get(url, timeout=10)
        except (ConnectionError, Timeout) as exc:
            raise PipelineTestError(f"API became unavailable while polling job {job_id}") from exc
        except RequestException as exc:
            raise PipelineTestError(f"Failed while polling job {job_id}: {exc}") from exc

        payload = parse_response(response, "poll job status")
        status = payload.get("status")
        print(f"Job {job_id} status: {status}")

        if status in {"completed", "failed"}:
            return payload
        time.sleep(POLL_INTERVAL_SECONDS)

    raise PipelineTestError(f"Timed out after {POLL_TIMEOUT_SECONDS}s waiting for job {job_id}")


def fetch_results(job_id: str) -> dict[str, Any]:
    url = f"{API_BASE_URL}/jobs/{job_id}/results"
    try:
        response = requests.get(url, timeout=30)
    except (ConnectionError, Timeout) as exc:
        raise PipelineTestError(f"API unavailable while fetching results for job {job_id}") from exc
    except RequestException as exc:
        raise PipelineTestError(f"Failed to fetch results for job {job_id}: {exc}") from exc

    return parse_response(response, "fetch job results")


def parse_response(response: Response, action: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise PipelineTestError(f"Could not parse API response during {action}: HTTP {response.status_code}") from exc

    if response.status_code >= 400:
        raise PipelineTestError(f"API error during {action}: HTTP {response.status_code} - {payload}")
    if not isinstance(payload, dict):
        raise PipelineTestError(f"Unexpected API response during {action}: {payload}")
    return payload


def print_results(results: dict[str, Any]) -> None:
    cleaned_transactions = results.get("cleaned_transactions") or []
    anomalies = results.get("anomalies") or []
    category_breakdown = results.get("category_breakdown") or []
    narrative_summary = results.get("narrative_summary") or {}

    print("\nPipeline Results")
    print("================")
    print(f"Total cleaned rows: {len(cleaned_transactions)}")
    print(f"Anomaly count: {len(anomalies)}")

    print("\nCategory breakdown:")
    if category_breakdown:
        for item in category_breakdown:
            print(
                f"- {item.get('category')}: "
                f"{item.get('count')} transactions, total={item.get('total_amount')}"
            )
    else:
        print("- No category breakdown returned")

    print("\nNarrative summary:")
    if narrative_summary:
        for key, value in narrative_summary.items():
            print(f"- {key}: {value}")
    else:
        print("- No narrative summary returned")


if __name__ == "__main__":
    raise SystemExit(main())
