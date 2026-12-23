# Build context: repo root (see infra/docker-compose.yml).
# shared-contracts is a path dependency (../../shared-contracts), so the
# image mirrors the repo layout under /app.
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_REQUESTS_TIMEOUT=300
RUN pip install poetry==2.5.1
WORKDIR /app/services/scoring-service
COPY shared-contracts /app/shared-contracts
COPY services/scoring-service/pyproject.toml services/scoring-service/poetry.lock ./
RUN poetry install --only=main --no-root
COPY services/scoring-service/src ./src
RUN poetry install --only=main

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/services/scoring-service/.venv/bin:$PATH"
WORKDIR /app/services/scoring-service
COPY --from=build /app /app
COPY services/scoring-service/migrations ./migrations
COPY services/scoring-service/alembic.ini ./
RUN useradd --create-home app
USER app
EXPOSE 8002
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn scoring.main:app --host 0.0.0.0 --port 8002"]
