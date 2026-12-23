#!/bin/sh
# web     : apply database migrations, then serve the app (default)
# worker  : Celery worker for background lead research (used when ENVIRONMENT=production)
# migrate : apply migrations and exit
# anything else is run as a command, e.g. "python scripts/a2a_demo_client.py --help"
set -e

case "${1:-web}" in
  web)
    if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
      echo "[Startup] applying database migrations"
      alembic upgrade head
    fi
    echo "[Startup] serving on port ${PORT:-8000}"
    # One worker on purpose: background loops and the rate limiter live in this process.
    exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" \
      --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"
    ;;
  worker)
    exec celery -A workers.celery_app.celery_app worker --loglevel=info --concurrency="${CELERY_CONCURRENCY:-2}"
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
