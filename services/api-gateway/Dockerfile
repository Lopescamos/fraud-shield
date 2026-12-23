# Build context: repo root (see infra/docker-compose.yml).
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_REQUESTS_TIMEOUT=300
RUN pip install poetry==2.5.1
WORKDIR /app/services/api-gateway
COPY services/api-gateway/pyproject.toml services/api-gateway/poetry.lock ./
RUN poetry install --only=main --no-root
COPY services/api-gateway/src ./src
RUN poetry install --only=main

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/services/api-gateway/.venv/bin:$PATH"
WORKDIR /app/services/api-gateway
COPY --from=build /app /app
RUN useradd --create-home app
USER app
EXPOSE 8000
CMD ["uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
