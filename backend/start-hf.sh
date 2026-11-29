#!/bin/sh
set -e

alembic upgrade head
celery -A app.workers.celery_app worker -Q default,ocr,ai -c 2 --loglevel=info &
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-7860}"
