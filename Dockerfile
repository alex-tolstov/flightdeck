FROM node:22-alpine AS web-builder
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.14-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --extra postgres --extra mcp --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra postgres --extra mcp
COPY --from=web-builder /web/dist ./web/dist

RUN useradd --create-home flightdeck && mkdir -p /data && chown flightdeck /data
USER flightdeck
ENV FLIGHTDECK_CONFIG=/config/config.yaml
EXPOSE 8787
CMD ["/app/.venv/bin/flightdeck", "serve", "--host", "0.0.0.0"]
