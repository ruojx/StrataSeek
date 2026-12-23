FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY strataseek/ strataseek/
COPY migrations/ migrations/
COPY alembic.ini ./
RUN uv sync --frozen --no-dev
EXPOSE 8000
CMD ["uv","run","--no-sync","uvicorn","strataseek.api.app:app","--host","0.0.0.0","--port","8000","--workers","2"]
