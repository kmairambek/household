FROM ghcr.io/astral-sh/uv:0.8.22 AS uv
FROM python:3.13-slim AS backend
COPY --from=uv /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=180
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY config ./config
COPY household ./household
COPY household_sdk ./household_sdk
COPY manage.py ./
COPY deploy/migrate.py ./deploy/migrate.py
RUN useradd --uid 10001 --create-home household && mkdir -p /var/lib/household/objects && chown -R household:household /app /var/lib/household
USER household
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["python", "manage.py", "runbolt", "--host", "0.0.0.0", "--port", "8000", "--no-admin"]

FROM node:24-alpine AS web-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM caddy:2-alpine AS web
COPY --from=web-build /build/dist /srv
COPY deploy/Caddyfile /etc/caddy/Caddyfile

FROM python:3.13-slim AS webhook-receiver
RUN useradd --uid 10001 --create-home receiver && mkdir /data && chown receiver:receiver /data
COPY deploy/webhook_receiver.py /app/receiver.py
USER receiver
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python", "/app/receiver.py"]

FROM python:3.13-slim AS speech
COPY --from=uv /uv /bin/
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY speech/pyproject.toml speech/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY speech/server.py ./server.py
RUN useradd --uid 10001 --create-home speech && mkdir /models && chown speech:speech /models
USER speech
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" HF_HUB_DISABLE_TELEMETRY=1 HF_HOME=/models/hf HF_HUB_DISABLE_XET=1
CMD ["python", "server.py"]

FROM postgres:17-alpine AS backup
RUN apk add --no-cache python3 restic && adduser -D -u 10001 backup && mkdir -p /backups /objects && chown backup:backup /backups /objects
COPY scripts/backup.py scripts/restore_check.py /app/
USER backup
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PGCONNECT_TIMEOUT=10
CMD ["python3", "/app/backup.py"]
