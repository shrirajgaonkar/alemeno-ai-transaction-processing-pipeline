from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings
from app.core.startup import StartupCheckError, verify_postgres_connection


def main() -> int:
    try:
        verify_postgres_connection(settings)
    except StartupCheckError as exc:
        print(f"PostgreSQL connection failed: {exc}", file=sys.stderr)
        return 1

    safe_url = make_url(settings.database_url).render_as_string(hide_password=True)
    print(f"PostgreSQL connection: ok ({safe_url})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
