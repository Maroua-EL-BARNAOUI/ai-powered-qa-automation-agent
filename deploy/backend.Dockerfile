# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.11.1 AS uv-bin

FROM python:3.12-slim-bookworm AS dependencies
COPY --from=uv-bin /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/qa-venv
WORKDIR /build
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-bookworm AS runtime
ENV PATH="/opt/qa-venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 qa && useradd --uid 10001 --gid qa --create-home qa \
    && install -d -o qa -g qa -m 0750 /var/lib/qa/evidence
WORKDIR /app
COPY --from=dependencies /opt/qa-venv /opt/qa-venv
COPY backend/alembic.ini ./backend/alembic.ini
COPY backend/migrations ./backend/migrations
COPY examples/cart_demo.py ./examples/cart_demo.py
USER qa
CMD ["python", "-m", "uvicorn", "qa_agent.api.main:create_app", "--factory", "--host", "0.0.0.0", "--no-access-log"]

FROM runtime AS browser
USER root
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*
USER qa
