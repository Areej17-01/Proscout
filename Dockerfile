# Proscout: one image for the web app and the Celery worker.
#
#   docker build -t proscout .
#   docker run --env-file .env -p 8000:8000 proscout          # web app (runs migrations first)
#   docker run --env-file .env proscout worker                 # Celery worker (lead research in production)
#
# Run ONE web container per database: the follow-up scheduler, signal scans and webhook
# delivery loops run inside the web process, and the API rate limiter is in memory.

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    # Writable places for the local memory store and the embedding model cache.
    FASTEMBED_CACHE_PATH=/data/fastembed \
    HOME=/home/app

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Application code (see .dockerignore for what is left out, including .env).
COPY alembic.ini main.py ./
COPY alembic ./alembic
COPY agents ./agents
COPY api ./api
COPY database ./database
COPY evaluation ./evaluation
COPY frontend ./frontend
COPY integrations ./integrations
COPY orchestrator ./orchestrator
COPY proscout ./proscout
COPY schemas ./schemas
COPY scripts ./scripts
COPY services ./services
COPY workers ./workers
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Run as a non-root user. /data holds the embedded Qdrant store and model cache;
# mount a volume there to keep them across restarts.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data \
    && chown -R app:app /data \
    && sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && chmod +x /usr/local/bin/docker-entrypoint.sh
USER app
VOLUME ["/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz', timeout=4)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["web"]
