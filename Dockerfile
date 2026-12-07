FROM python:3.13-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

FROM python:3.13-slim
WORKDIR /app
COPY --from=deps /app/.venv .venv
COPY *.py ./
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER 65534
EXPOSE 5000
# threads, so a slow ArgoCD call doesn't block Slack's next request
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--threads", "4", "--no-control-socket", "--access-logfile", "-", "main:app"]
