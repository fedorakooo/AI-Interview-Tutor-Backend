FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir poetry==2.1.3

WORKDIR /app

COPY libs/ai_providers /libs/ai_providers
COPY libs/contracts /libs/contracts
COPY workers/ai-processing/poetry.lock workers/ai-processing/pyproject.toml ./

RUN poetry config virtualenvs.create false \
    && poetry install --only main --no-root --no-interaction --no-ansi


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=builder /usr/local/lib/python3.12 /usr/local/lib/python3.12
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /libs/ai_providers /libs/ai_providers
COPY --from=builder /libs/contracts /libs/contracts

COPY workers/ai-processing/src ./src

CMD ["python3", "-m", "src.main"]
