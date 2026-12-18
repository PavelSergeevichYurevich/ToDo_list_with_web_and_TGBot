#!/bin/sh
# Azure App Service Linux, Python 3.12. Never fall back to local demo storage.
set -eu
: "${DATABASE_URL:?Configure the dedicated PostgreSQL database}"
export COOKIE_SECURE=1
python -m alembic upgrade head
exec python -m uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1 --no-access-log
