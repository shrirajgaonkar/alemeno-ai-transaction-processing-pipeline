from __future__ import annotations

import os
import subprocess
import sys
import time
import argparse
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CSV_PATH = Path(r"D:\transactions.csv")
API_BASE_URL = "http://127.0.0.1:8000"
POLL_INTERVAL_SECONDS = 2
POLL_TIMEOUT_SECONDS = 300
STARTUP_TIMEOUT_SECONDS = 45

REQUIRED_COLUMNS = [
    "merchant",
    "amount",
    "currency",
    "status",
    "account_id",
]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


class Verification:
    def __init__(self, csv_path: Path = CSV_PATH) -> None:
        self.failures: list[str] = []
        self.started_processes: list[subprocess.Popen[str]] = []
        self.database_ok = False
        self.redis_ok = False
        self.csv_path = csv_path
        self.env = os.environ.copy()
        self.env.setdefault("APP_ENV", "development")

    def run(self) -> int:
        try:
            self.check_database()
            self.check_redis()
            self.check_migrations()
            self.check_csv()
            self.ensure_api()
            self.ensure_worker()
            job_id = self.upload_csv()
            status_payload = self.poll_job(job_id)
            self.check_results(job_id, status_payload)
        finally:
            self.stop_started_processes()

        if self.failures:
            print("FAILED CHECKS:")
            for failure in self.failures:
                print(f"- {failure}")
            return 1

        print("ASSIGNMENT READY")
        return 0

    def check_database(self) -> None:
        try:
            from app.core.startup import verify_postgres_connection

            with quiet_startup_logger():
                verify_postgres_connection()
            self.database_ok = True
            print("✓ Database connection")
        except Exception as exc:
            self.failures.append(f"Database connection: {exc}")

    def check_redis(self) -> None:
        try:
            from app.core.startup import verify_redis_connection

            with quiet_startup_logger():
                verify_redis_connection()
            self.redis_ok = True
            print("✓ Redis connection")
        except Exception as exc:
            self.failures.append(f"Redis connection: {exc}")

    def check_migrations(self) -> None:
        if not self.database_ok:
            return
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            print("✓ Alembic migrations")
        else:
            output = (result.stderr or result.stdout).strip()
            self.failures.append(f"Alembic migrations: {output}")

    def check_csv(self) -> None:
        try:
            if not self.csv_path.exists():
                raise RuntimeError(f"CSV file not found: {self.csv_path}")
            df = pd.read_csv(self.csv_path)
            normalized_columns = {str(column).strip().lower() for column in df.columns}
            missing = [column for column in REQUIRED_COLUMNS if column not in normalized_columns]
            if missing:
                raise RuntimeError(f"missing required columns: {', '.join(missing)}")
            if df.empty:
                raise RuntimeError("CSV contains headers but no transaction rows")
            print("✓ CSV file and schema")
        except Exception as exc:
            self.failures.append(f"CSV validation: {exc}")

    def ensure_api(self) -> None:
        if self.failures:
            return
        if self.health_ok():
            print("✓ API startup")
            return

        api_log = ROOT / "verify_api.log"
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=ROOT,
            env=self.env,
            stdout=api_log.open("w", encoding="utf-8"),
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.started_processes.append(process)

        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            if self.health_ok():
                print("✓ API startup")
                return
            time.sleep(1)

        log_tail = read_tail(api_log)
        self.failures.append(f"API startup: health check failed. See {api_log}. {log_tail}")

    def ensure_worker(self) -> None:
        if self.failures:
            return

        worker_log = ROOT / "verify_worker.log"
        process = subprocess.Popen(
            [sys.executable, "-m", "celery", "-A", "app.workers.celery_app", "worker", "--loglevel=info", "-P", "solo"],
            cwd=ROOT,
            env=self.env,
            stdout=worker_log.open("w", encoding="utf-8"),
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.started_processes.append(process)

        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            log_text = worker_log.read_text(encoding="utf-8", errors="replace") if worker_log.exists() else ""
            if "ready" in log_text.lower():
                print("✓ Worker startup")
                return
            time.sleep(1)

        log_tail = read_tail(worker_log)
        self.failures.append(f"Worker startup: Celery worker did not become ready. See {worker_log}. {log_tail}")

    def upload_csv(self) -> str | None:
        if self.failures:
            return None
        try:
            with self.csv_path.open("rb") as file_handle:
                response = requests.post(
                    f"{API_BASE_URL}/jobs/upload",
                    files={"file": (self.csv_path.name, file_handle, "text/csv")},
                    timeout=30,
                )
            payload = parse_response(response)
            job_id = payload.get("job_id")
            if not job_id:
                raise RuntimeError(f"upload response did not include job_id: {payload}")
            print("✓ CSV upload")
            return str(job_id)
        except Exception as exc:
            self.failures.append(f"CSV upload: {exc}")
            return None

    def poll_job(self, job_id: str | None) -> dict[str, Any] | None:
        if self.failures or not job_id:
            return None
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                response = requests.get(f"{API_BASE_URL}/jobs/{job_id}/status", timeout=10)
                payload = parse_response(response)
                status = payload.get("status")
                if status == "completed":
                    print("✓ Background processing completed")
                    return payload
                if status == "failed":
                    raise RuntimeError(payload.get("error_message") or payload)
            except Exception as exc:
                self.failures.append(f"Background processing: {exc}")
                return None
            time.sleep(POLL_INTERVAL_SECONDS)

        self.failures.append(f"Background processing: timed out after {POLL_TIMEOUT_SECONDS}s waiting for job {job_id}")
        return None

    def check_results(self, job_id: str | None, status_payload: dict[str, Any] | None) -> None:
        if self.failures or not job_id or not status_payload:
            return
        try:
            response = requests.get(f"{API_BASE_URL}/jobs/{job_id}/results", timeout=30)
            results = parse_response(response)
            cleaned = results.get("cleaned_transactions") or []
            narrative = (results.get("narrative_summary") or {}).get("narrative")
            if not cleaned:
                raise RuntimeError("results contained no cleaned transactions")
            if not narrative:
                raise RuntimeError("narrative summary was empty")
            print("✓ Result retrieval")
            print("✓ Narrative generation")
        except Exception as exc:
            self.failures.append(f"Result retrieval or narrative generation: {exc}")

    def health_ok(self) -> bool:
        try:
            response = requests.get(f"{API_BASE_URL}/health", timeout=5)
            payload = response.json()
            return response.status_code == 200 and payload == {"database": "ok", "redis": "ok", "api": "ok"}
        except Exception:
            return False

    def stop_started_processes(self) -> None:
        for process in reversed(self.started_processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()


def parse_response(response: requests.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"HTTP {response.status_code}; response was not JSON") from exc
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {payload}")
    if not isinstance(payload, dict):
        raise RuntimeError(f"unexpected response payload: {payload}")
    return payload


def read_tail(path: Path, line_count: int = 20) -> str:
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-line_count:])


@contextmanager
def quiet_startup_logger() -> Any:
    import logging

    logger = logging.getLogger("app.core.startup")
    previous_disabled = logger.disabled
    logger.disabled = True
    try:
        yield
    finally:
        logger.disabled = previous_disabled


def main() -> int:
    parser = argparse.ArgumentParser(description="Run assignment readiness checks.")
    parser.add_argument("--csv", default=str(CSV_PATH), help=f"CSV file path. Defaults to {CSV_PATH}.")
    args = parser.parse_args()
    return Verification(csv_path=Path(args.csv)).run()


if __name__ == "__main__":
    raise SystemExit(main())
