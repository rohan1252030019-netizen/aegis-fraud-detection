FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update && apt-get upgrade -y --no-install-recommends && \
    apt-get install -y --no-install-recommends \
    gcc libpq-dev curl postgresql-client && \
    rm -rf /var/lib/apt/lists/*

COPY apps/api/pyproject.toml apps/api/requirements.txt ./

RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.11.0+cpu && \
    pip install --no-cache-dir --upgrade "setuptools>=78.1.1" "wheel>=0.46.2" "urllib3>=2.8.0"

COPY apps/api /app
COPY ml /app/ml
COPY config /app/config
COPY scripts /app/scripts

RUN rm -rf /app/audit_anchors/* /app/uploads/* /app/*.db* && \
    useradd --create-home --uid 10001 aegis && \
    mkdir -p /app/audit_anchors /app/uploads && \
    chown -R aegis:aegis /app
USER aegis

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health/live || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
