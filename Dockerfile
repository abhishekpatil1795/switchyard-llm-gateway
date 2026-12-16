FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY gateway gateway
USER 10001
CMD [".venv/bin/uvicorn","gateway.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
