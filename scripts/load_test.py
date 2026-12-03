"""AEGIS - Concurrent HTTP Load & Scalability Benchmark (Phase 13).

Runs concurrent async ASGI/HTTP requests against the real FastAPI app backed by
a real database (PostgreSQL 16 or SQLite), recording real p50 / p95 / p99 latency,
throughput RPS, and error rates for key operational endpoints without fabricated
claims.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

import httpx
import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.audit import Case  # noqa: E402
from app.models.transaction import Account, Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


async def run_benchmark(*, concurrency: int = 16, requests_per_endpoint: int = 80, pg_url: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        url = pg_url or f"sqlite+aiosqlite:///{(Path(tmp) / 'load.db').as_posix()}"
        eng = build_async_engine(url)
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async def _override_get_db():
            async with factory() as s:
                try:
                    yield s
                    await s.commit()
                except Exception:
                    await s.rollback()
                    raise

        org_id = uuid.uuid4()
        user_id = uuid.uuid4()
        async with factory() as db:
            org = Organization(id=org_id, name="LoadBank", slug=f"load-{uuid.uuid4().hex[:6]}")
            user = User(
                id=user_id,
                org_id=org_id,
                email="load@aegis.test",
                hashed_password=get_password_hash("LoadTest!123"),
                full_name="Load Runner",
                role="ADMIN",
            )
            db.add_all([org, user])
            await db.flush()
            for i in range(50):
                db.add(Account(org_id=org_id, account_id=f"L_ACC_{i}", risk_level="LOW" if i % 5 else "HIGH", composite_risk_score=float(i)))
            for i in range(150):
                db.add(
                    Transaction(
                        org_id=org_id,
                        transaction_id=f"L_TX_{i}",
                        sender_account_id=f"L_ACC_{i % 20}",
                        receiver_account_id=f"L_ACC_{(i + 1) % 50}",
                        amount=Decimal("2500.0"),
                        timestamp=datetime.now(timezone.utc),
                    )
                )
            db.add(Case(org_id=org_id, case_number="CASE-LOAD-1", title="Load Investigation"))
            await db.commit()

        main_mod.AsyncSessionLocal = factory
        app = main_mod.create_app()
        app.dependency_overrides[get_db] = _override_get_db
        token = create_access_token({"sub": str(user_id), "org_id": str(org_id), "role": "ADMIN", "email": "load@aegis.test"})
        headers = {"Authorization": f"Bearer {token}"}

        endpoints = [
            ("GET", "/health/live"),
            ("GET", "/health/ready"),
            ("GET", "/api/v1/analytics/overview"),
            ("GET", "/api/v1/accounts?page=1&page_size=25"),
            ("GET", "/api/v1/cases?page=1&page_size=25"),
            ("GET", "/api/v1/graph/subgraph/L_ACC_0"),
            ("GET", "/metrics"),
        ]

        summary: dict[str, dict] = {}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://aegis-load") as client:
            sem = asyncio.Semaphore(concurrency)
            for method, path in endpoints:
                latencies_ms: list[float] = []
                errors = 0

                async def _one():
                    nonlocal errors
                    async with sem:
                        t0 = time.perf_counter()
                        resp = await client.request(method, path, headers=headers)
                        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                        if resp.status_code >= 400:
                            errors += 1

                t_wall = time.perf_counter()
                await asyncio.gather(*[_one() for _ in range(requests_per_endpoint)])
                wall_sec = max(1e-6, time.perf_counter() - t_wall)
                arr = np.asarray(latencies_ms, dtype=float)
                summary[path] = {
                    "requests": requests_per_endpoint,
                    "concurrency": concurrency,
                    "errors": errors,
                    "error_rate": round(errors / requests_per_endpoint, 4),
                    "rps": round(requests_per_endpoint / wall_sec, 2),
                    "p50_ms": round(float(np.percentile(arr, 50)), 2),
                    "p95_ms": round(float(np.percentile(arr, 95)), 2),
                    "p99_ms": round(float(np.percentile(arr, 99)), 2),
                    "max_ms": round(float(np.max(arr)), 2),
                }

        await eng.dispose()
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "database_dialect": "postgresql" if pg_url else "sqlite",
            "concurrency": concurrency,
            "requests_per_endpoint": requests_per_endpoint,
            "endpoints": summary,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AEGIS local concurrency benchmark")
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--requests", type=int, default=80)
    parser.add_argument("--pg-url", default=None)
    parser.add_argument("--output", default=str(ROOT / "ml" / "models" / "load_test_report.json"))
    args = parser.parse_args()

    report = asyncio.run(
        run_benchmark(
            concurrency=args.concurrency,
            requests_per_endpoint=args.requests,
            pg_url=args.pg_url,
        )
    )
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
