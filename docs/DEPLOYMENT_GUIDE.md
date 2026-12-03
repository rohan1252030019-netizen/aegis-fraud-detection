# AEGIS Enterprise Deployment & Operational Guide

## 1. Deployment Topologies

AEGIS supports two fully functional operating topologies:

| Topology | Database | Background Tasks | Audit Signing | Verified Status | Typical Environment |
|---|---|---|---|---|---|
| **Local Development** | SQLite (with unified JSON/UUID types) | In-process leased worker threadpool | Local file anchoring | ✅ **PASS** (Fully verified) | Analyst workstation / demo |
| **Distributed Enterprise** | PostgreSQL 16 (with connection pooling) | Celery worker fleet + Redis broker | Ed25519 asymmetric + S3/WORM | ✅ **PASS** (PostgreSQL 16 verified in WSL2) | Staging / Private Banking Cloud |
| **Containerized Stack** | Docker Compose (API + Worker + DB + Redis) | Celery + Redis | Environment key injection | ⚠️ **CONFIGURED** (Host Docker daemon stopped) | Production cluster |

---

## 2. Prerequisites & Environment Configuration

### System Requirements
- **OS:** Linux (Ubuntu 22.04+ / Debian 12+) or Windows 11 with WSL2.
- **Python:** Python 3.11 – 3.13.
- **Node.js:** Node.js v18+ (tested on Node v24).
- **PostgreSQL:** PostgreSQL 15 or 16.
- **Redis:** Redis 7.0+ (optional for local mode, required for Celery/distributed rate limiting).

### Environment Variables (`.env`)
Create `.env` in the repository root or `apps/api/.env`:

```ini
# Environment Mode
ENVIRONMENT=production
DEBUG=false
SECRET_KEY=generate_a_64_character_hex_random_secret_here

# Database Configuration (PostgreSQL 16)
DATABASE_URL=postgresql+asyncpg://aegis:CHANGE_ME_PASSWORD@127.0.0.1:5432/aegis
DB_POOL_SIZE=20
DB_MAX_OVERFLOW=10
DB_TIMEOUT=30

# Background Tasks & Worker (Celery + Redis)
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/1
REDIS_URL=redis://127.0.0.1:6379/2
WORKER_CONCURRENCY=4

# Cryptographic Audit Signing (Ed25519)
AUDIT_SIGNING_KEY_ID=key-2026-prod
AUDIT_SIGNING_PRIVATE_KEY=32_byte_raw_private_key_hex_string
AUDIT_ANCHOR_DIR=./audit_anchors
AUDIT_S3_BUCKET=my-compliance-audit-worm-bucket
AWS_REGION=us-east-1

# Frontend Configuration
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
NEXT_PUBLIC_DEMO_MODE=false
```

---

## 3. Database Migration & Provisioning

AEGIS uses Alembic for versioned, non-destructive schema migrations.

```bash
# Apply all migrations up to head (creates missing tables and indexes idempotently)
python scripts/migrate_database.py

# Provision initial tenant and administrator user
python scripts/create_user.py \
    --email admin@enterprise.bank \
    --full-name "Chief Risk Officer" \
    --org "Enterprise Fraud Operations" \
    --role ADMIN
```

---

## 4. Launching the Services

### 4.1. Distributed Production Mode (Celery + Redis + FastAPI)

1. **Start Redis & PostgreSQL:**
   ```bash
   sudo systemctl start postgresql
   sudo systemctl start redis-server
   ```

2. **Start Celery Distributed Worker Fleet:**
   ```bash
   cd apps/api
   celery -A app.worker.celery_app.celery worker --loglevel=info --concurrency=4
   ```

3. **Start FastAPI Gateway:**
   ```bash
   cd apps/api
   python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
   ```

4. **Build & Start Next.js Frontend:**
   ```bash
   cd apps/web
   npm install
   npm run build
   npm run start -- -p 3000
   ```

---

### 4.2. Lightweight Local Development Mode (Zero-Config)

When Redis or PostgreSQL are absent, AEGIS automatically falls back to an in-memory threadpool worker and SQLite database:

```bash
# 1. Migrate SQLite
python scripts/migrate_database.py

# 2. Provision Dev User
python scripts/create_user.py --email analyst@local.dev --full-name "Analyst" --org "Local Bank" --role ADMIN

# 3. Start API (defaults to local mode with SQLite and leased thread worker)
cd apps/api
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 4. Start Frontend
cd apps/web
npm run dev
```

---

## 5. Docker Compose Deployment

The complete multi-container stack is defined in `docker-compose.yml`:

```bash
# Build and start all services
docker compose build
docker compose up -d

# Check service health
docker compose ps
```

The stack includes:
- `postgres`: PostgreSQL 16 database with persistent volume and `pg_isready` healthcheck.
- `redis`: Redis 7 alpine with `redis-cli ping` healthcheck.
- `migrate`: Ephemeral container running `scripts/migrate_database.py` on startup.
- `api`: FastAPI application running under non-root user `aegis` on port 8000.
- `worker`: Celery worker fleet processing `investigations` queue.
- `beat`: Celery Beat scheduler for automated checkpoints.
- `web`: Next.js 14 production build on port 3000.
- `prometheus`: Prometheus server scraping `/metrics` on port 9090.
