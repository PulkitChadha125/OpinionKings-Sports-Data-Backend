# OpinionKings sports data backend
# Build + run: docker compose up -d --build   (see docker-compose.yml)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

WORKDIR /app

# Runtime deps only: asyncpg is only for a Postgres DATABASE_URL (we use SQLite), pytest/respx are for tests.
COPY requirements.txt .
RUN grep -vE '^(asyncpg|pytest|respx)' requirements.txt > /tmp/req.txt \
    && pip install -r /tmp/req.txt \
    && rm /tmp/req.txt

# Non-root user. UID 1000 = the usual first Linux user, so the ./data bind mount is writable on the server.
RUN useradd --uid 1000 --create-home appuser \
    && mkdir -p /data && chown appuser:appuser /data

COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser scripts ./scripts

USER appuser

# SQLite DB and MasterContract.csv live in /data (mounted from ./data on the host), so they survive rebuilds.
ENV DATABASE_URL=sqlite+aiosqlite:////data/sportdata.db \
    MASTER_CONTRACT_PATH=/data/MasterContract.csv

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

# One worker on purpose: live hub, WebSocket upstreams and caches are in-process state.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
