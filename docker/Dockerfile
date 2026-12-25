# Stage 1: Build frontend
FROM node:24-bookworm-slim AS frontend

RUN npm install -g pnpm@10.34.6

WORKDIR /build

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY frontend/ .
RUN pnpm build

# Stage 2: Build backend
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS backend

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

WORKDIR /app

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/src/ ./src/
RUN uv sync --frozen --no-dev --no-editable

# Stage 3: Runtime
FROM python:3.12-slim-bookworm

ENV PATH=/app/.venv/bin:$PATH
ENV STATIC_DIR=/app/static
ENV GEOIP_PATH=/app/geoip/country.mmdb
ENV CONFIG_DIR=/config
ENV DATA_DIR=/data
ENV PUID=1000
ENV PGID=1000
ENV UMASK=022
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

COPY --from=backend /app/.venv /app/.venv
COPY --from=frontend /build/dist /app/static

VOLUME ["/config", "/data"]

EXPOSE 8080

COPY docker/entrypoint.sh /entrypoint.sh
COPY docker/healthcheck.py /healthcheck.py
RUN chmod 0755 /entrypoint.sh /healthcheck.py

HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "/healthcheck.py"]

# Create the directory first: ADD --chmod sets mode 0644 on the file, not a 0644 directory.
RUN mkdir -p -m 0755 /app/geoip

ADD --chmod=644 https://github.com/sapics/ip-location-db/releases/download/latest/user-country.mmdb /app/geoip/country.mmdb

# License texts for this program and the reused third-party work.
RUN mkdir -p -m 0755 /app/licenses
COPY --chmod=644 LICENSE THIRD_PARTY_NOTICES.md /app/licenses/

# Last so the cached layers above stay valid across commits.
ARG GIT_SHA=
ENV GIT_SHA=${GIT_SHA}

ENTRYPOINT ["/entrypoint.sh"]
