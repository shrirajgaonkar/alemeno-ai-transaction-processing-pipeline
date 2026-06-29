# AI Transaction Processing Pipeline

Production-ready FastAPI backend for uploading transaction CSVs, cleaning and enriching data, detecting anomalies, classifying uncategorised transactions with Gemini 1.5 Flash, and returning job summaries.

## Tech Stack

- FastAPI
- PostgreSQL
- SQLAlchemy 2.x
- Alembic
- Celery + Redis
- Pandas
- Gemini 1.5 Flash API
- Docker & Docker Compose

## Architecture

```mermaid
flowchart LR
    Client[Client] --> API[FastAPI API]
    API --> DB[(PostgreSQL)]
    API --> Redis[(Redis Broker)]
    Redis --> Worker[Celery Worker]
    Worker --> DB
    Worker --> Pandas[Pandas Cleaning + Anomaly Detection]
    Worker --> Gemini[Gemini 1.5 Flash]
    Worker --> Summary[Summary Builder]
```

## Local Setup

Use this mode when PostgreSQL and Redis are running on your machine or through WSL.

Create a local `.env` from `.env.example` if needed:

```bash
cp .env.example .env
```

Expected local values:

```env
POSTGRES_USER=postgres
POSTGRES_PASSWORD=Shriraj@2004
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=transactions
DATABASE_URL=postgresql+psycopg2://postgres:Shriraj%402004@localhost:5432/transactions
REDIS_URL=redis://localhost:6379/0
GEMINI_API_KEY=
APP_ENV=development
UPLOAD_DIR=uploads
```

### PostgreSQL Setup

Install PostgreSQL locally or in WSL, then create the database:

```bash
createdb -U postgres transactions
```

If your PostgreSQL password, user, port, or host differs, update the `POSTGRES_*` values in `.env`. `DATABASE_URL` may be omitted; the app builds it with URL encoding automatically.

### Redis Setup

Install Redis locally or in WSL and start it on port `6379`.

On WSL/Linux:

```bash
redis-server
```

### Install And Migrate

```bat
scripts\setup_local.bat
```

This installs dependencies, creates the `uploads/` directory, runs Alembic migrations, verifies PostgreSQL, and verifies Redis.

You can also run migrations manually:

```bash
alembic upgrade head
```

### Start FastAPI

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

or:

```bat
scripts\start_api.bat
```

### Start Celery

```bash
celery -A app.workers.celery_app worker --loglevel=info
```

or:

```bat
scripts\start_worker.bat
```

The application verifies PostgreSQL and Redis connections on startup and prints actionable errors if either service is unavailable.

### Running the test pipeline

With PostgreSQL, Redis, FastAPI, and Celery running locally, use the review script to upload `D:\transactions.csv` and print pipeline results:

```bash
python scripts/test_local_pipeline.py
python scripts/test_local_pipeline.py --csv "D:\transactions.csv"
```

The script validates the CSV schema, uploads it to `POST /jobs/upload`, polls `GET /jobs/{job_id}/status` every 2 seconds, then fetches `GET /jobs/{job_id}/results`. It prints raw rows, cleaned rows, anomaly count, category breakdown, and narrative summary.

Required CSV columns:

- `merchant`
- `amount`
- `currency`
- `status`
- `account_id`

Optional columns such as `txn_id`, `date`, `category`, and `notes` are accepted and normalized when present.

### Assignment verification

Run the full local readiness check after PostgreSQL and Redis are available:

```bash
python scripts/verify_assignment.py
python scripts/verify_assignment.py --csv "D:\transactions.csv"
```

The verifier checks PostgreSQL, Redis, Alembic migrations, API startup, worker startup, CSV upload, background processing, result retrieval, and narrative generation. It prints `ASSIGNMENT READY` when every check passes, otherwise it prints `FAILED CHECKS:` with details.

## Docker Setup

Use this mode for assignment submission. No manual PostgreSQL, Redis, database creation, or migration setup is required.

Optionally add your Gemini key to `.env`:

```env
GEMINI_API_KEY=your_api_key_here
```

If `GEMINI_API_KEY` is not configured, uncategorised transactions are classified with a deterministic fallback and marked `llm_failed=true`, so the pipeline still completes.

Start the full stack:

```bash
docker compose up --build
```

The API will be available at:

- `http://localhost:8000`
- Swagger docs: `http://localhost:8000/docs`
- Health check: `http://localhost:8000/health`

PostgreSQL, Redis, FastAPI, and the Celery worker are all managed by Docker Compose. PostgreSQL creates the `transactions` database automatically, Alembic migrations run automatically before the API starts, and the Celery worker connects to Redis and PostgreSQL through Docker service names. Containers build `DATABASE_URL` from `POSTGRES_*` values with `POSTGRES_HOST=postgres`, so local `localhost` settings do not leak into Docker.

## CSV Format

Required columns:

- `merchant`
- `amount`
- `currency`
- `status`
- `account_id`

Optional columns:

- `txn_id`
- `date`
- `category`
- `notes`

Cleaning rules:

- Dates are normalized from `DD-MM-YYYY`, `YYYY/MM/DD`, or common parseable formats.
- Dollar symbols and commas are removed from amounts.
- `currency` and `status` are uppercased.
- Missing categories become `Uncategorised`.
- Duplicate rows are removed.
- Missing `txn_id` values are replaced with UUIDs.

## API Examples

Upload a CSV:

```bash
curl -X POST "http://localhost:8000/jobs/upload" \
  -F "file=@transactions.csv"
```

Response:

```json
{
  "job_id": "15ea05f8-1fd1-4ec3-b2f6-e0c24f23a09e",
  "status": "pending"
}
```

List jobs:

```bash
curl "http://localhost:8000/jobs"
curl "http://localhost:8000/jobs?status=completed"
```

Check job status:

```bash
curl "http://localhost:8000/jobs/15ea05f8-1fd1-4ec3-b2f6-e0c24f23a09e/status"
```

Fetch results:

```bash
curl "http://localhost:8000/jobs/15ea05f8-1fd1-4ec3-b2f6-e0c24f23a09e/results"
```

Results include:

- Cleaned transactions
- Anomalies
- Category breakdown
- Narrative summary

## Anomaly Detection

A transaction is flagged when:

- `amount > 3x` the median transaction amount for the same `account_id`.
- `currency = USD` and merchant is one of `Swiggy`, `Ola`, or `IRCTC`.

## LLM Categorization

Transactions with missing categories are classified into:

- Food
- Shopping
- Travel
- Transport
- Utilities
- Cash Withdrawal
- Entertainment
- Other

Gemini calls are batched using `LLM_BATCH_SIZE`. Failed LLM calls retry up to `LLM_MAX_RETRIES` with exponential backoff. If retries are exhausted, affected rows are marked `llm_failed=true` and processing continues.

## Configuration

Configuration is centralized in `app/core/config.py` with Pydantic Settings.

Important variables:

- `DATABASE_URL`
- `REDIS_URL`
- `GEMINI_API_KEY`
- `APP_ENV`
- `UPLOAD_DIR`
- `GEMINI_MODEL`
- `LLM_BATCH_SIZE`
- `LLM_MAX_RETRIES`
- `UPLOAD_MAX_BYTES`
- `LOG_LEVEL`

Required configuration variables are `REDIS_URL`, `APP_ENV`, and `UPLOAD_DIR`. Local development values are provided in `.env.example`; `DATABASE_URL` may be supplied directly or built automatically from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`, and `POSTGRES_DB`. `GEMINI_API_KEY` may be blank, in which case the deterministic fallback classifier is used and rows are marked `llm_failed=true`.

Database configuration is centralized in Pydantic settings. For local development, `.env` points to `localhost`; for Docker, `docker-compose.yml` sets `POSTGRES_HOST=postgres` and lets the app build an encoded `DATABASE_URL`. Alembic reads the same Pydantic settings, so migrations use the same connection target as the application.

### PostgreSQL password encoding

Passwords with special characters must be URL-encoded inside `DATABASE_URL`. The settings helper `build_database_url()` uses `urllib.parse.quote_plus()` so `Shriraj@2004` becomes `Shriraj%402004`.

This connection string is valid:

```env
DATABASE_URL=postgresql+psycopg2://postgres:Shriraj%402004@localhost:5432/transactions
```

If `DATABASE_URL` is omitted or empty, the app builds it automatically from `POSTGRES_*` variables. If a raw URL accidentally contains an unencoded password such as `postgresql+psycopg2://postgres:Shriraj@2004@localhost:5432/transactions`, startup normalizes it before validation.

`APP_ENV` labels the runtime mode for health checks and logs. It does not rewrite database hostnames in application code.

If configuration is invalid, startup fails with a message beginning `Invalid application configuration. Check your .env file.` followed by the specific field issue.

## Troubleshooting

### Database Connection Errors

If startup prints `PostgreSQL is unavailable`, check:

- Local mode: PostgreSQL is running and `transactions` exists.
- Local mode: `.env` uses `localhost`, for example `postgresql+psycopg2://postgres:Shriraj%402004@localhost:5432/transactions`.
- Docker mode: use `docker compose up --build`; Compose creates PostgreSQL automatically and the app builds the container database URL from `POSTGRES_*` values.

### Redis Connection Errors

If startup prints `Redis is unavailable`, check:

- Local mode: Redis is running on `localhost:6379`.
- WSL mode: Redis is running inside WSL and reachable from your shell.
- Docker mode: use `docker compose up --build`; Compose waits for the Redis healthcheck.

### Alembic Migration Issues

If migrations fail locally:

```bash
alembic current
alembic upgrade head
```

Confirm `DATABASE_URL` points to the database you created. In Docker mode, migrations run automatically from the API container after PostgreSQL is healthy.

## Migration Workflow

Alembic uses the same centralized Pydantic settings as the application. `alembic/env.py` reads `settings.database_url`, so migrations always target the database configured by `DATABASE_URL`.

Common commands:

```bash
alembic upgrade head
alembic current
alembic history
```

Create a new migration after changing SQLAlchemy models:

```bash
alembic revision --autogenerate -m "describe change"
```

Review autogenerated migrations before committing them, then apply with:

```bash
alembic upgrade head
```

The initial migration creates:

- `jobs`
- `transactions`
- `job_summaries`
- `job_status` PostgreSQL enum
- Transaction indexes for `job_id` and `(job_id, txn_id)`
