FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir poetry==2.1.3

WORKDIR /deps
COPY pyproject.toml poetry.lock ./
RUN poetry config virtualenvs.create false \
    && poetry install --only e2e --no-root --no-interaction --no-ansi --no-cache

# The test code is mounted by docker-compose.e2e.yaml.
WORKDIR /e2e
CMD ["pytest"]
