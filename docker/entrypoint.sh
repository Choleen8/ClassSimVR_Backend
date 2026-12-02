#!/bin/sh
set -eu

echo "Preparing PostgreSQL schema"
python scripts/prepare_database.py

echo "Starting ClassSimVR API"
exec uvicorn classsimvr.app:app --host 0.0.0.0 --port 8000 --workers "${WEB_CONCURRENCY:-1}"
