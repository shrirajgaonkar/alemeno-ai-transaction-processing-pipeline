#!/usr/bin/env bash
set -euo pipefail

export APP_ENV="${APP_ENV:-development}"
uvicorn app.main:app --reload
