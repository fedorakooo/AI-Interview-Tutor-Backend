#!/bin/sh
set -e

echo "Running database migrations..."
# The migrator role owns the tables; the application itself connects without the right to change them.
POSTGRES_USER="${POSTGRES_MIGRATOR_USER:-$POSTGRES_USER}" \
  POSTGRES_PASSWORD="${POSTGRES_MIGRATOR_PASSWORD:-$POSTGRES_PASSWORD}" \
  alembic upgrade head
unset POSTGRES_MIGRATOR_USER POSTGRES_MIGRATOR_PASSWORD

echo "Starting user-management service..."
exec uvicorn src.main:app --host 0.0.0.0 --port 8000
