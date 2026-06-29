#!/usr/bin/env bash
set -euo pipefail

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

mkdir -p uploads
python -c "from app.core.config import settings; settings.upload_dir.mkdir(parents=True, exist_ok=True)"

python -c "from app.core.startup import run_startup_checks; run_startup_checks()"
alembic upgrade head
