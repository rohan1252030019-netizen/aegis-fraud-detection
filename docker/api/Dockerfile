FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev curl && \
    rm -rf /var/lib/apt/lists/*

COPY apps/api/pyproject.toml ./pyproject.toml

# Runtime dependencies required by the ML pipeline that were missing from the
# original image: torch (temporal transformer), shap (attribution), joblib
# (Isolation Forest artifact) and aiosqlite (local async engine).
RUN pip install --no-cache-dir \
    fastapi "uvicorn[standard]" "sqlalchemy[asyncio]" asyncpg aiosqlite \
    pydantic pydantic-settings python-jose[cryptography] passlib[bcrypt] bcrypt \
    pandas numpy scikit-learn networkx aiofiles python-multipart structlog \
    redis celery shap joblib && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch

COPY apps/api /app
COPY ml /app/ml

RUN useradd --create-home --uid 10001 aegis && chown -R aegis:aegis /app
USER aegis

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
