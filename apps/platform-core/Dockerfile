FROM python:3.12-slim AS builder

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir poetry==2.1.3

COPY libs/ai_providers /libs/ai_providers
COPY libs/contracts /libs/contracts
COPY libs/jwt_handler /libs/jwt_handler
COPY apps/platform-core/poetry.lock apps/platform-core/pyproject.toml ./

RUN python -m venv /venv \
    && VIRTUAL_ENV=/venv poetry install --only main --no-root --no-interaction --no-ansi --no-cache

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PATH=/venv/bin:$PATH

RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /venv /venv
COPY --from=builder /libs/ai_providers /libs/ai_providers
COPY --from=builder /libs/contracts /libs/contracts
COPY --from=builder /libs/jwt_handler /libs/jwt_handler

COPY apps/platform-core/alembic.ini ./
COPY apps/platform-core/migrations ./migrations
COPY apps/platform-core/src ./src
# The migration job runs in this image and applies the history of the notification worker too.
COPY workers/notification/alembic.ini ./notification/
COPY workers/notification/migrations ./notification/migrations

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=5 --start-period=30s \
    CMD curl -f http://localhost:8000/health || exit 1

# Request paths can contain invitation tokens, so the access log is off.
CMD ["uvicorn", "platform_core.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
