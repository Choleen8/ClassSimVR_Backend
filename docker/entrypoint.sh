#!/bin/sh
set -eu

echo "Preparing PostgreSQL schema"
python scripts/prepare_database.py

if [ "${WEB_CONCURRENCY:-1}" != "1" ]; then
    echo "WEB_CONCURRENCY must be 1: microphone coordination and persona memory are process-local" >&2
    exit 1
fi

echo "Starting ClassSimVR API"
exec uvicorn classsimvr.app:app --host 0.0.0.0 --port 8000 --workers 1 --no-access-log
