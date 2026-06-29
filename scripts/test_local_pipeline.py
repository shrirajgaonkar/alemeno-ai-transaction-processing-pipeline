from __future__ import annotations

import sys
import time
import argparse
import os
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests import Response
from requests.exceptions import ConnectionError, RequestException, Timeout

CSV_PATH = Path(r"D:\transactions.csv")
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8010")
POLL_INTERVAL_SECONDS = 2
POLL_TIMEOUT_SECONDS = 300

REQUIRED_COLUMNS = [
    "merchant",
    "amount",
    "currency",
    "status",
    "account_id",
]


class LocalPipelineError(RuntimeError):
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload a CSV and verify the local transaction pipeline.")
    parser.add_argument("--csv", default=str(CSV_PATH), help=f"CSV file path. Defaults to {CSV_PATH}.")
    parser.add_argument("--api-base-url", default=API_BASE_URL, help=f"API base URL. Defaults to {API_BASE_URL}.")
    args = parser.parse_args()
    csv_path = Path(args.csv)
    api_base_url = str(args.api_base_url).rstrip("/")

    try:
        total_rows = validate_csv(csv_path)
        job_id = upload_csv(csv_path, api_base_url)
        status_payload = poll_until_finished(job_id, api_base_url)
        if status_payload.get("status") != "completed":
            raise LocalPipelineError(
                f"Processing failed for job {job_id}: {status_payload.get('error_message') or status_payload}"
            )
        results = fetch_results(job_id, api_base_url)
        print_results(total_rows, status_payload, results)
        return 0
    except LocalPipelineError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted while waiting for pipeline results.", file=sys.stderr)
        return 130


def validate_csv(path: Path) -> int:
    if not path.exists():
        raise LocalPipelineError(f"CSV file not found: {path}")
    if not path.is_file():
        raise LocalPipelineError(f"CSV path is not a file: {path}")

    try:
        df = pd.read_csv(path)
    except Exception as exc:
        raise LocalPipelineError(f"Invalid CSV format in {path}: {exc}") from exc

    normalized_columns = {str(column).strip().lower() for column in df.columns}
    missing = [column for column in REQUIRED_COLUMNS if column not in normalized_columns]
    if missing:
        raise LocalPipelineError(f"CSV is missing required columns: {', '.join(missing)}")
    if df.empty:
        raise LocalPipelineError("CSV contains headers but no transaction rows")

    print(f"CSV schema OK: {path} ({len(df)} rows)")
    return int(len(df))


def upload_csv(path: Path, api_base_url: str) -> str:
    url = f"{api_base_url}/jobs/upload"
    try:
        with path.open("rb") as file_handle:
            response = requests.post(url, files={"file": (path.name, file_handle, "text/csv")}, timeout=30)
    except (ConnectionError, Timeout) as exc:
        raise LocalPipelineError(
            f"API unavailable at {api_base_url}. Start it with scripts\\start_api.bat."
        ) from exc
    except RequestException as exc:
        raise LocalPipelineError(f"Failed to upload CSV: {exc}") from exc

    payload = parse_response(response, "upload CSV")
    job_id = payload.get("job_id")
    if not job_id:
        raise LocalPipelineError(f"Upload response did not include job_id: {payload}")

    print(f"Uploaded CSV. job_id={job_id}")
    return str(job_id)


def poll_until_finished(job_id: str, api_base_url: str) -> dict[str, Any]:
    url = f"{api_base_url}/jobs/{job_id}/status"
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS

    while time.monotonic() < deadline:
        try:
            response = requests.get(url, timeout=10)
        except (ConnectionError, Timeout) as exc:
            raise LocalPipelineError(f"API became unavailable while polling job {job_id}") from exc
        except RequestException as exc:
            raise LocalPipelineError(f"Failed while polling job {job_id}: {exc}") from exc

        payload = parse_response(response, "poll job status")
        status = payload.get("status")
        print(f"Job {job_id} status: {status}")

        if status in {"completed", "failed"}:
            return payload
        time.sleep(POLL_INTERVAL_SECONDS)

    raise LocalPipelineError(f"Timed out after {POLL_TIMEOUT_SECONDS}s waiting for job {job_id}")


def fetch_results(job_id: str, api_base_url: str) -> dict[str, Any]:
    url = f"{api_base_url}/jobs/{job_id}/results"
    try:
        response = requests.get(url, timeout=30)
    except (ConnectionError, Timeout) as exc:
        raise LocalPipelineError(f"API unavailable while fetching results for job {job_id}") from exc
    except RequestException as exc:
        raise LocalPipelineError(f"Failed to fetch results for job {job_id}: {exc}") from exc

    return parse_response(response, "fetch job results")


def parse_response(response: Response, action: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise LocalPipelineError(f"Could not parse API response during {action}: HTTP {response.status_code}") from exc

    if response.status_code >= 400:
        raise LocalPipelineError(f"API error during {action}: HTTP {response.status_code} - {payload}")
    if not isinstance(payload, dict):
        raise LocalPipelineError(f"Unexpected API response during {action}: {payload}")
    return payload


def print_results(total_rows: int, status_payload: dict[str, Any], results: dict[str, Any]) -> None:
    cleaned_transactions = results.get("cleaned_transactions") or []
    anomalies = results.get("anomalies") or []
    category_breakdown = results.get("category_breakdown") or []
    narrative_summary = results.get("narrative_summary") or {}

    print("\nPipeline Results")
    print("================")
    print(f"Raw rows: {status_payload.get('row_count_raw', total_rows)}")
    print(f"Cleaned rows: {status_payload.get('row_count_clean', len(cleaned_transactions))}")
    print(f"Anomaly count: {len(anomalies)}")

    print("\nCategory breakdown:")
    if category_breakdown:
        for item in category_breakdown:
            print(f"- {item.get('category')}: {item.get('count')} transactions, total={item.get('total_amount')}")
    else:
        print("- No category breakdown returned")

    print("\nNarrative summary:")
    narrative = narrative_summary.get("narrative")
    if narrative:
        print(narrative)
    elif narrative_summary:
        for key, value in narrative_summary.items():
            print(f"- {key}: {value}")
    else:
        print("- No narrative summary returned")


if __name__ == "__main__":
    raise SystemExit(main())
