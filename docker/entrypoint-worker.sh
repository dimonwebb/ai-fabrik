#!/usr/bin/env bash
set -e

export PYTHONPATH=/app
alembic upgrade head
exec celery -A app.tasks worker --loglevel=INFO
