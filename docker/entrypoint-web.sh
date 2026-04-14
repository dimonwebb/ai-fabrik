#!/usr/bin/env bash
set -e

export PYTHONPATH=/app
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${APP_PORT:-8080}"
