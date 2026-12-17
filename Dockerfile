FROM python:3.14-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
COPY pyproject.toml uv.lock .python-version ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.14-slim

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LEGO_MCP_DATA_DIR=/app/data
RUN groupadd --gid 10001 lego && useradd --uid 10001 --gid lego --no-create-home lego
COPY --from=builder /app/.venv /app/.venv
COPY data/sets.csv data/themes.csv data/minifigs.csv /app/data/
USER 10001:10001
VOLUME ["/app/data"]
EXPOSE 8000
ENTRYPOINT ["lego-mcp"]
