FROM python:3.11-slim AS server-base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy
WORKDIR /app
RUN pip install --no-cache-dir uv==0.7.21
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev && useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
CMD ["sh", "-c", ".venv/bin/python -m alembic upgrade head && .venv/bin/python -m uvicorn server.main:app --host 0.0.0.0 --port 8000"]

FROM server-base AS analysis-worker
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ngspice && rm -rf /var/lib/apt/lists/*
USER appuser
CMD [".venv/bin/analysis-worker"]

FROM server-base AS document-parser
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libseccomp2 && rm -rf /var/lib/apt/lists/*
USER appuser

FROM server-base AS api
