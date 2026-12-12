#!/bin/bash
set -euo pipefail

echo "=== Installing dependencies ==="
pip install -r requirements.txt

echo "=== Collecting static files ==="
python manage.py collectstatic --noinput --clear

echo "=== Running database migrations ==="
if [[ "${VERCEL_ENV:-}" == "production" && "${RUN_DATABASE_MIGRATIONS:-0}" == "1" ]]; then
    if [[ -z "${DATABASE_URL:-}" || -z "${DJANGO_PII_ENCRYPTION_KEY:-}" || -z "${DJANGO_PII_LOOKUP_KEY:-}" ]]; then
        echo "ERROR: production migrations require DATABASE_URL and both account PII keys."
        exit 1
    fi
    if [[ -n "${MIGRATION_DATABASE_URL:-}" ]]; then
        export DATABASE_URL="$MIGRATION_DATABASE_URL"
    fi
    python manage.py migrate --noinput
    echo "Migrations complete."
else
    echo "Skipping migrations outside an explicitly enabled production build."
fi

echo "=== Build complete ==="
