FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    DATA_DIR=/var/data \
    PUBLIC_BASE_URL=http://localhost:8000

WORKDIR /app

# libgomp1 is required by scipy; curl backs the container healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY app ./app
COPY skills ./skills
COPY server.py ./
COPY tests ./tests
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 qacp && mkdir -p /var/data && chown -R qacp:qacp /var/data /app
USER qacp

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

CMD ["sh", "-c", "uvicorn app.http_server:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
