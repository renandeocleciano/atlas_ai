# API and worker image. The dashboard runs separately (pnpm dev / its own image).
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY packages ./packages
COPY apps/api ./apps/api
COPY workers ./workers
COPY migrations ./migrations
COPY alembic.ini ./
COPY config ./config
COPY datasets ./datasets
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 atlas && mkdir -p artifacts && chown -R atlas artifacts
USER atlas
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8080
CMD ["uvicorn", "atlas_api.main:app", "--host", "0.0.0.0", "--port", "8080"]
