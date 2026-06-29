#!/usr/bin/env bash
set -euo pipefail

export APP_ENV="${APP_ENV:-development}"
celery -A app.workers.celery_app worker --loglevel=info
