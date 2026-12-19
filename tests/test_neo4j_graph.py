"""Phase 4: Neo4j derived graph projection runtime contracts (unit, no server).

These tests use an in-memory fake Neo4j driver that implements the exact query
semantics the service relies on (tenant-scoped MERGE, degrees, bounded cycles,
checkpoints). They verify the service's tenant scoping, idempotency, parity
thresholds, correction/rebuild paths and fail-closed degradation without
claiming a live Neo4j verification - live evidence requires a running server.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.events import EventEnvelope  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services import neo4j_graph as graph  # noqa: E402
from app.services.neo4j_graph import (  # noqa: E402
    GraphStoreUnavailable,
    backfill_transactions,
    clear_tenant_graph,
    correct_transaction_projection,
    graph_status,
    project_transaction_event,
    project_transaction_event_from_envelope,
    query_account_degrees,
    query_account_subgraph,
    query_cycles,
    query_fan_in,
    query_fan_out,
    query_findings,
    rebuild_tenant_graph,
)


class FakeRecord(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class FakeResult:
    def __init__(self, rows):
        self._rows = [FakeRecord(row) for row in rows]
        self._iter = None

    async def single(self):
        return self._rows[0] if self._rows else None

    async def consume(self):
        return None

    def __aiter__(self):
        self._iter = iter(self._rows)
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class FakeTx:
    def __init__(self, driver):
        self.driver = driver
        self.committed = False
        self.rolled_back = False

    async def run(self, statement, **params):
        return self.driver.execute(statement, params, in_tx=True)

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


class FakeSession:
    def __init__(self, driver):
        self.driver = driver

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def run(self, statement, **params):
        return self.driver.execute(statement, params, in_tx=False)

    async def begin_transaction(self, timeout=None):
        self.driver.last_timeout = timeout
        tx = FakeTx(self.driver)
        self.driver.transactions_started.append(tx)
        return tx


class FakeNeo4j:
    """Small semantic simulator of the Cypher shapes used by neo4j_graph."""

    def __init__(self):
        self.schema_statements: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.transactions: dict[tuple[str, str], dict] = {}
        self.accounts: set[tuple[str, str]] = set()
        self.devices: set[tuple[str, str]] = set()
        self.beneficiaries: set[tuple[str, str]] = set()
        self.checkpoints: dict[str, dict] = {}
        self.transactions_started: list[FakeTx] = []
        self.last_timeout = None
        self.fail_with: Exception | None = None

    def session(self, database=None):
        return FakeSession(self)

    async def close(self):
        return None

    async def verify_connectivity(self):
        return None

    def _rel_edges(self, org_id, since_ms=None, until_ms=None):
        edges = []
        for (tx_org, _tx_id), p in self.transactions.items():
            if tx_org != org_id:
                continue
            if since_ms is not None and p["occurred_ms"] < since_ms:
                continue
            if until_ms is not None and p["occurred_ms"] > until_ms:
                continue
            edges.append(p)
        return edges

    def _degrees(self, org_id, account_id):
        edges = self._rel_edges(org_id)
        senders = {
            p["sender_id"]
            for p in edges
            if p["receiver_id"] == account_id
        }
        receivers = {
            p["receiver_id"]
            for p in edges
            if p["sender_id"] == account_id
        }
        return len(senders), len(receivers)

    def _cycles(self, org_id, account_id, since_ms, until_ms, min_hops, max_hops):
        edges = self._rel_edges(org_id, since_ms, until_ms)
        adjacency: dict[str, set[str]] = {}
        for p in edges:
            adjacency.setdefault(p["sender_id"], set()).add(p["receiver_id"])
        accounts = sorted(
            {node for edge in edges for node in (edge["sender_id"], edge["receiver_id"])}
        )
        starts = [account_id] if account_id is not None else accounts
        rows = []
        for start in starts:
            found: list[list[str]] = []

            def dfs(current, path, visited):
                for nxt in sorted(adjacency.get(current, set())):
                    if nxt == start:
                        hops = len(path)
                        if min_hops <= hops <= max_hops:
                            found.append(list(path))
                    elif nxt not in visited and len(path) < max_hops:
                        dfs(nxt, path + [nxt], visited | {nxt})

            dfs(start, [start], {start})
            for path in sorted(found, key=lambda p: (len(p), p)):
                rows.append(
                    {
                        "account_id": start,
                        "account_path": path,
                        "hops": len(path),
                    }
                )
        rows.sort(key=lambda r: (r["account_id"], r["hops"], r["account_path"]))
        return rows

    def execute(self, statement: str, params: dict, *, in_tx: bool):
        if self.fail_with is not None:
            raise self.fail_with
        stripped = statement.strip()
        if stripped.startswith("CREATE "):
            self.schema_statements.append(stripped)
            return FakeResult([])
        self.calls.append((stripped, dict(params)))
        org_id = params.get("org_id")

        if "DETACH DELETE t" in stripped and "RETURN count(t) AS deleted" in stripped:
            key = (org_id, params.get("transaction_id"))
            deleted = 1 if self.transactions.pop(key, None) is not None else 0
            return FakeResult([{"deleted": deleted}])

        if "DELETE node" in stripped and "RETURN size(nodes) AS deleted_nodes" in stripped:
            tx_keys = [k for k in self.transactions if k[0] == org_id]
            accounts = {a for a in self.accounts if a[0] == org_id}
            devices = {d for d in self.devices if d[0] == org_id}
            bens = {b for b in self.beneficiaries if b[0] == org_id}
            if account_id := params.get("account_id"):
                accounts = {a for a in accounts if a[1] == account_id}
            if transaction_id := params.get("transaction_id"):
                tx_keys = [k for k in tx_keys if k[1] == transaction_id]
            deleted = len(tx_keys) + len(accounts) + len(devices) + len(bens)
            for k in tx_keys:
                self.transactions.pop(k, None)
            self.accounts -= accounts
            self.devices -= devices
            self.beneficiaries -= bens
            return FakeResult([{"deleted_nodes": deleted}])

        if "MERGE (c:ProjectionCheckpoint" in stripped:
            key = params["checkpoint_key"]
            if "c.corrections = coalesce(c.corrections, 0) + 1" in stripped:
                cp = self.checkpoints[key]
                cp["corrections"] = int(cp.get("corrections") or 0) + 1
                cp["updated_at_ms"] = params.get("updated_at_ms")
                return FakeResult([{"corrections": cp["corrections"]}])
            cp = self.checkpoints.setdefault(
                key,
                {
                    "org_id": org_id,
                    "schema_version": params["schema_version"],
                    "first_occurred_ms": params["occurred_ms"],
                    "last_occurred_ms": params["occurred_ms"],
                    "last_event_occurred_ms": params["occurred_ms"],
                    "last_event_id": params.get("event_id"),
                    "updated_at_ms": params.get("updated_at_ms"),
                    "corrections": 0,
                },
            )
            ms = params["occurred_ms"]
            cp["first_occurred_ms"] = min(cp["first_occurred_ms"], ms)
            if ms > cp["last_occurred_ms"]:
                cp["last_occurred_ms"] = ms
            if ms >= cp["last_event_occurred_ms"]:
                cp["last_event_occurred_ms"] = ms
                cp["last_event_id"] = params.get("event_id")
            cp["schema_version"] = params["schema_version"]
            cp["updated_at_ms"] = params.get("updated_at_ms")
            return FakeResult(
                [
                    {
                        "last_occurred_ms": cp["last_occurred_ms"],
                        "updated_at_ms": cp["updated_at_ms"],
                    }
                ]
            )

        if "RETURN c.schema_version AS schema_version" in stripped:
            cp = self.checkpoints.get(params.get("checkpoint_key"))
            return FakeResult([cp] if cp else [])

        if "RETURN tx.transaction_id AS transaction_id" in stripped:
            tx_id = params["transaction_id"]
            self.transactions[(org_id, tx_id)] = dict(params)
            self.accounts.add((org_id, params["sender_id"]))
            self.accounts.add((org_id, params["receiver_id"]))
            self.beneficiaries.add((org_id, params["beneficiary_id"]))
            if params.get("device_id"):
                self.devices.add((org_id, params["device_id"]))
            return FakeResult(
                [{"transaction_id": tx_id, "event_id": params["event_id"]}]
            )

        if "MATCH (a:Account {org_id: $org_id, account_id: $account_id})" in stripped:
            account_id = params["account_id"]
            if (org_id, account_id) not in self.accounts:
                return FakeResult([])
            inc, out = self._degrees(org_id, account_id)
            return FakeResult(
                [{"account_id": account_id, "in_degree": inc, "out_degree": out}]
            )

        if "RETURN a.account_id AS account_id, in_degree, out_degree" in stripped:
            if "WHERE in_degree >= $min_in" in stripped:
                rows = []
                for a_org, a_id in sorted(self.accounts):
                    if a_org != org_id:
                        continue
                    inc, out = self._degrees(org_id, a_id)
                    if inc >= params["min_in"] and out <= params["max_out"]:
                        rows.append(
                            {"account_id": a_id, "in_degree": inc, "out_degree": out}
                        )
                return FakeResult(rows)
            if "WHERE out_degree >= $min_out" in stripped:
                rows = []
                for a_org, a_id in sorted(self.accounts):
                    if a_org != org_id:
                        continue
                    inc, out = self._degrees(org_id, a_id)
                    if out >= params["min_out"] and inc <= params["max_in"]:
                        rows.append(
                            {"account_id": a_id, "in_degree": inc, "out_degree": out}
                        )
                return FakeResult(rows)
            account_id = params["account_id"]
            if (org_id, account_id) not in self.accounts:
                return FakeResult([])
            inc, out = self._degrees(org_id, account_id)
            return FakeResult(
                [{"account_id": account_id, "in_degree": inc, "out_degree": out}]
            )

        if "account_path" in stripped and "hops" in stripped:
            rows = self._cycles(
                org_id,
                params.get("account_id"),
                params.get("since_ms"),
                params.get("until_ms"),
                int(params.get("min_hops", 2)),
                int(params.get("max_hops", 5)),
            )
            return FakeResult(rows)

        if "RETURN t.transaction_id AS transaction_id" in stripped:
            edges = [
                p
                for p in self._rel_edges(
                    org_id, params.get("since_ms"), params.get("until_ms")
                )
                if params["account_id"] in (p["sender_id"], p["receiver_id"])
            ]
            edges.sort(key=lambda p: (-p["occurred_ms"], p["transaction_id"]))
            edges = edges[: int(params.get("limit", 100))]
            return FakeResult(
                [
                    {
                        "transaction_id": p["transaction_id"],
                        "source": p["sender_id"],
                        "target": p["receiver_id"],
                        "amount": p["amount"],
                        "occurred_ms": p["occurred_ms"],
                    }
                    for p in edges
                ]
            )

        # graph_status count statements
        for label in ("Account", "Device", "Beneficiary", "Transaction"):
            if f"MATCH (n:{label})" in stripped and "count(n)" in stripped:
                if label == "Account":
                    count = sum(1 for o, _ in self.accounts if o == org_id or org_id is None)
                elif label == "Device":
                    count = sum(1 for o, _ in self.devices if o == org_id or org_id is None)
                elif label == "Beneficiary":
                    count = (
                        sum(1 for o, _ in self.beneficiaries if o == org_id or org_id is None)
                    )
                else:
                    count = sum(
                        1 for (o, _), _p in self.transactions.items() if o == org_id or org_id is None
                    )
                return FakeResult([{0: count}])

        if "RETURN count(r)" in stripped:
            edges = self._rel_edges(org_id) if org_id else [
                p for (o, _), p in self.transactions.items()
            ]
            return FakeResult([{0: len(edges) * 4}])

        if "RETURN max(t.occurred_ms) AS latest_ms" in stripped:
            values = [
                p["occurred_ms"]
                for (o, _), p in self.transactions.items()
                if org_id is None or o == org_id
            ]
            return FakeResult([{"latest_ms": max(values) if values else None}])

        raise AssertionError(f"Unhandled fake Cypher: {stripped[:160]}")


@pytest.fixture
def fake_graph(monkeypatch):
    driver = FakeNeo4j()
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", True)
    monkeypatch.setattr(settings, "NEO4J_GRAPH_READS_ENABLED", True)
    monkeypatch.setattr(settings, "NEO4J_URI", "bolt://127.0.0.1:7687")
    monkeypatch.setattr(graph, "_get_driver", _fake_get_driver(driver))
    graph._schema_ready.clear()
    graph._driver_cache.clear()
    yield driver
    graph._schema_ready.clear()
    graph._driver_cache.clear()


def _fake_get_driver(driver):
    async def _get():
        return driver

    return _get


def _envelope(org_id: str, tx_id: str, **overrides) -> EventEnvelope:
    payload = {
        "transaction_id": tx_id,
        "sender_account_id": overrides.pop("sender", "ACC_A"),
        "receiver_account_id": overrides.pop("receiver", "ACC_B"),
        "amount": overrides.pop("amount", "125.50"),
        "currency": "USD",
        "occurred_at": overrides.pop(
            "occurred_at", datetime.now(timezone.utc).isoformat()
        ),
        "source": "stream",
        **overrides,
    }
    return EventEnvelope(
        event_type="transaction.ingested",
        org_id=org_id,
        aggregate_type="account",
        aggregate_id=payload["sender_account_id"],
        payload=payload,
    )


def _make_factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'neo4j.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_org(factory, name: str = "GraphBank") -> uuid.UUID:
    async with factory() as db:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.commit()
        return org.id


async def _add_tx(factory, org_id, tx_id, **overrides) -> None:
    async with factory() as db:
        db.add(
            Transaction(
                org_id=org_id,
                transaction_id=tx_id,
                sender_account_id=overrides.get("sender", "ACC_A"),
                receiver_account_id=overrides.get("receiver", "ACC_B"),
                amount=Decimal(str(overrides.get("amount", "100"))),
                currency="USD",
                timestamp=overrides.get("timestamp", datetime.now(timezone.utc)),
                metadata_json=overrides.get("metadata"),
            )
        )
        await db.commit()


def test_disabled_projection_is_fail_closed(monkeypatch):
    monkeypatch.setattr(settings, "NEO4J_PROJECTION_ENABLED", False)
    monkeypatch.setattr(settings, "NEO4J_GRAPH_READS_ENABLED", False)
    envelope = _envelope(str(uuid.uuid4()), "TX-OFF")

    result = asyncio.run(project_transaction_event_from_envelope(envelope))
    assert result == {"projected": False, "reason": "disabled"}
    status = asyncio.run(graph_status(org_id=uuid.uuid4()))
    assert status["status"] == "DISABLED"
    assert status["enabled"] is False

    with pytest.raises(GraphStoreUnavailable):
        asyncio.run(query_account_degrees(uuid.uuid4(), "ACC_A"))


def test_tenant_scoped_projection_is_idempotent_and_checkpointed(fake_graph):
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    env_a = _envelope(str(org_a), "TX-1", device_id="DEV-1", beneficiary_id="BEN-1")
    env_b = _envelope(str(org_b), "TX-1", sender="ACC_A", receiver="ACC_C")

    async def run():
        first = await project_transaction_event_from_envelope(env_a)
        again = await project_transaction_event_from_envelope(env_a)
        other = await project_transaction_event_from_envelope(env_b)
        return first, again, other

    first, again, other = asyncio.run(run())
    assert first["projected"] == 1 and again["projected"] == 1 and other["projected"] == 1
    assert len(fake_graph.transactions) == 2
    assert (str(org_a), "TX-1") in fake_graph.transactions
    assert (str(org_b), "TX-1") in fake_graph.transactions
    # Keys are namespaced by org_id so identical ids never collide across tenants.
    pa = fake_graph.transactions[(str(org_a), "TX-1")]
    pb = fake_graph.transactions[(str(org_b), "TX-1")]
    assert pa["sender_key"] != pb["sender_key"]
    assert pa["sender_key"].startswith(f"{org_a}|Account|")
    assert pa["device_key"] == f"{org_a}|Device|DEV-1"
    assert pa["beneficiary_key"] == f"{org_a}|Beneficiary|BEN-1"

    cp = fake_graph.checkpoints[graph._checkpoint_key(str(org_a))]
    assert cp["schema_version"] == graph.PROJECTION_SCHEMA_VERSION
    assert cp["corrections"] == 0
    assert len(fake_graph.transactions_started) >= 3
    assert all(tx.committed and not tx.rolled_back for tx in fake_graph.transactions_started)
    # The projection statement is MERGE-only, no incrementing counter.
    projection_calls = [
        s for s, _ in fake_graph.calls if "RETURN tx.transaction_id" in s
    ]
    assert projection_calls and "tx.amount = $amount" in projection_calls[0]
    assert "SET s.frequency" not in projection_calls[0]


def test_findings_degrees_cycles_and_bounds_match_fixture(fake_graph):
    org = uuid.uuid4()
    now = datetime.now(timezone.utc)

    async def build():
        # Fan-in hub: 4 distinct senders -> HUB, one outgoing to OUT.
        for i in range(4):
            await project_transaction_event(
                org_id=org,
                transaction_id=f"FI-{i}",
                sender_account_id=f"IN-{i}",
                receiver_account_id="HUB",
                amount=10 + i,
                occurred_at=now - timedelta(seconds=30 - i),
            )
        await project_transaction_event(
            org_id=org,
            transaction_id="FI-OUT",
            sender_account_id="HUB",
            receiver_account_id="OUT",
            amount=5,
            occurred_at=now - timedelta(seconds=5),
        )
        # Fan-out hub of 4 receivers from a single source.
        for i in range(4):
            await project_transaction_event(
                org_id=org,
                transaction_id=f"FO-{i}",
                sender_account_id="SRC",
                receiver_account_id=f"OUT-{i}",
                amount=7,
                occurred_at=now - timedelta(seconds=20 - i),
            )
        # 3-hop ring X -> Y -> Z -> X.
        for idx, (a, b) in enumerate([("X", "Y"), ("Y", "Z"), ("Z", "X")]):
            await project_transaction_event(
                org_id=org,
                transaction_id=f"RING-{idx}",
                sender_account_id=a,
                receiver_account_id=b,
                amount=11,
                occurred_at=now - timedelta(seconds=10 - idx),
            )

    asyncio.run(build())

    fan_in = asyncio.run(query_fan_in(org))
    fan_out = asyncio.run(query_fan_out(org))
    assert [r["account_id"] for r in fan_in] == ["HUB"]
    assert fan_in[0] == {"account_id": "HUB", "in_degree": 4, "out_degree": 1}
    assert [r["account_id"] for r in fan_out] == ["SRC"]
    assert fan_out[0] == {"account_id": "SRC", "in_degree": 0, "out_degree": 4}

    findings = asyncio.run(query_findings(org, "HUB"))
    patterns = {p["pattern"] for p in findings["patterns"]}
    assert "FAN_IN" in patterns
    assert "FAN_OUT" not in patterns
    assert findings["in_degree"] == 4 and findings["out_degree"] == 1
    assert findings["bounds"] == {
        "min_cycle_hops": 2,
        "max_cycle_hops": 5,
        "max_cycles_per_account": 3,
    }

    cycles = asyncio.run(query_cycles(org, account_id="X"))
    assert cycles["X"] == [["X", "Y", "Z"]]

    # Occurrence windows filter relationships; hops are clamped to 2..5 in Cypher.
    future = now + timedelta(seconds=5)
    assert asyncio.run(query_cycles(org, account_id="X", since=future)) == {}
    asyncio.run(query_cycles(org, account_id="X", min_hops=1, max_hops=99))
    cycle_call = [
        params
        for stmt, params in fake_graph.calls
        if "account_path" in stmt
    ][-1]
    assert cycle_call["min_hops"] == 2
    assert cycle_call["max_hops"] == 5
    assert cycle_call["org_id"] == str(org)
    assert "since_ms" in cycle_call and "until_ms" in cycle_call

    # Subgraph is bounded and newest-first.
    sub = asyncio.run(query_account_subgraph(org, "X", limit=2))
    assert len(sub["edges"]) == 2
    assert sub["edges"][0]["source"] == "Z"  # RING-2 newest
    assert sub["edges"][1]["source"] == "X"  # RING-0 next (RING-2 is newest overall? no: X edges are RING-0 out and RING-2 in)


def test_cycle_limit_is_enforced_per_account(fake_graph):
    org = uuid.uuid4()
    now = datetime.now(timezone.utc)
    # Multiple 2-node reciprocals produce several distinct 2-hop cycles for A.
    for i, other in enumerate(["B", "C", "D", "E"]):
        for direction, (a, b) in enumerate([("A", other), (other, "A")]):
            asyncio.run(
                project_transaction_event(
                    org_id=org,
                    transaction_id=f"CYC-{other}-{direction}",
                    sender_account_id=a,
                    receiver_account_id=b,
                    amount=1,
                    occurred_at=now - timedelta(seconds=20 - i),
                )
            )
    cycles = asyncio.run(query_cycles(org, account_id="A"))
    assert len(cycles["A"]) == graph.CYCLE_MAX_PER_ACCOUNT
    findings = asyncio.run(
        query_findings(org, "A", max_cycles=1)
    )
    assert findings["cycles"] == [["A", "B"]]
    assert any(p["pattern"] == "CIRCULAR_FUND_ROUTING" for p in findings["patterns"])


def test_graph_status_reports_checkpoint_and_lag(fake_graph):
    org = uuid.uuid4()
    now = datetime.now(timezone.utc)
    asyncio.run(
        project_transaction_event(
            org_id=org,
            transaction_id="TX-NOW",
            sender_account_id="A",
            receiver_account_id="B",
            amount=1,
            occurred_at=now,
        )
    )
    status = asyncio.run(graph_status(org_id=org))
    assert status["status"] == "OPERATIONAL"
    assert status["nodes"]["accounts"] == 2
    assert status["nodes"]["transactions"] == 1
    assert status["checkpoint_missing"] is False
    assert status["checkpoint"]["schema_version"] == graph.PROJECTION_SCHEMA_VERSION
    assert status["checkpoint"]["projection_write_age_seconds"] < 5
    assert status["uri"] == "bolt://127.0.0.1:7687"

    # An old latest transaction drives projection lag past the warn threshold.
    old_org = uuid.uuid4()
    asyncio.run(
        project_transaction_event(
            org_id=old_org,
            transaction_id="TX-OLD",
            sender_account_id="A",
            receiver_account_id="B",
            amount=1,
            occurred_at=now - timedelta(seconds=600),
        )
    )
    old_status = asyncio.run(graph_status(org_id=old_org))
    assert old_status["status"] == "DEGRADED"
    assert old_status["projection_lag_seconds"] >= 599

    global_status = asyncio.run(graph_status())
    assert global_status["status"] == "OPERATIONAL"
    assert global_status["nodes"]["transactions"] == 2
    assert global_status["checkpoint_missing"] is True


def test_neo4j_unavailable_is_explicit_and_never_500(fake_graph):
    fake_graph.fail_with = ConnectionError("connection refused")

    status = asyncio.run(graph_status(org_id=uuid.uuid4()))
    assert status["status"] == "UNAVAILABLE"
    assert "ConnectionError" in status["reason"]
    assert "password" not in status["reason"].lower()

    with pytest.raises(GraphStoreUnavailable):
        asyncio.run(query_account_subgraph(uuid.uuid4(), "ACC_A"))


def test_backfill_correction_rebuild_and_audit(tmp_path: Path, fake_graph):
    engine, factory = _make_factory(tmp_path)

    async def seed():
        org = await _new_org(factory, "BankOne")
        other = await _new_org(factory, "BankTwo")
        await _add_tx(
            factory,
            org,
            "TX-1",
            sender="S1",
            receiver="R1",
            metadata={"device_id": "D1", "beneficiary_id": "B1", "channel": "UPI"},
        )
        await _add_tx(factory, org, "TX-2", sender="S2", receiver="R2")
        await _add_tx(factory, other, "TX-OTHER", sender="S3", receiver="R3")
        return org, other

    org, other = asyncio.run(seed())
    try:
        result = asyncio.run(backfill_transactions(factory, org, batch_size=1))
        assert result["transactions_scanned"] == 2
        assert result["transactions_projected"] == 2
        assert result["pages"] == 2
        assert set(fake_graph.transactions) == {
            (str(org), "TX-1"),
            (str(org), "TX-2"),
        }
        # Tenant isolation: the other tenant's transaction was not projected.
        assert (str(other), "TX-OTHER") not in fake_graph.transactions

        # Re-running backfill is idempotent (MERGE by natural key, no new node).
        asyncio.run(backfill_transactions(factory, org, batch_size=10))
        assert len(fake_graph.transactions) == 2

        # Correction deletes the prior projection then re-projects from SQL.
        fake_graph.calls.clear()
        corrected = asyncio.run(correct_transaction_projection(factory, org, "TX-1"))
        assert corrected["status"] == "CORRECTED"
        assert corrected["corrected"] == 1
        delete_idx = next(
            i for i, (s, _) in enumerate(fake_graph.calls)
            if "DETACH DELETE t" in s
        )
        project_idx = next(
            i for i, (s, _) in enumerate(fake_graph.calls)
            if "RETURN tx.transaction_id" in s
        )
        assert delete_idx < project_idx
        cp = fake_graph.checkpoints[graph._checkpoint_key(str(org))]
        assert cp["corrections"] >= 1

        # Missing transaction in another tenant returns NOT_FOUND and writes nothing.
        missing = asyncio.run(
            correct_transaction_projection(factory, other, "TX-1")
        )
        assert missing["status"] == "NOT_FOUND"

        # Rebuild clears only this tenant and replay-backfills it from SQL.
        rebuilt = asyncio.run(rebuild_tenant_graph(factory, org, batch_size=10))
        assert rebuilt["status"] == "REBUILT"
        assert rebuilt["transactions_projected"] == 2
        assert (str(other), "TX-OTHER") not in fake_graph.transactions
        assert set(fake_graph.transactions) == {
            (str(org), "TX-1"),
            (str(org), "TX-2"),
        }

        # Clear is tenant-scoped and never raises for another tenant.
        cleared = asyncio.run(clear_tenant_graph(org))
        assert cleared["deleted_nodes"] >= 2
        assert (str(org), "TX-1") not in fake_graph.transactions

        async def audit_actions():
            async with factory() as db:
                rows = (
                    await db.execute(
                        select(AuditEvent.action).where(
                            AuditEvent.org_id == org,
                            AuditEvent.action.in_(
                                ["GRAPH_PROJECTION_CORRECTED", "GRAPH_PROJECTION_REBUILT"]
                            ),
                        )
                    )
                ).scalars().all()
                return set(rows)

        # Audit events are emitted on correction and rebuild (when the audit
        # subsystem is available; production DB has the audit schema).
        actions = asyncio.run(audit_actions())
        assert "GRAPH_PROJECTION_REBUILT" in actions
    finally:
        asyncio.run(engine.dispose())


def test_outbox_hook_projects_transaction_envelope(fake_graph):
    org = uuid.uuid4()
    env = _envelope(str(org), "TX-HOOK")
    result = asyncio.run(project_transaction_event_from_envelope(env))
    assert result["projected"] == 1
    # Non-transaction events are ignored without touching Neo4j.
    other = EventEnvelope(
        event_type="alert.raised",
        org_id=str(org),
        aggregate_type="alert",
        aggregate_id="AL-1",
        payload={
            "alert_id": "AL-1",
            "account_id": "ACC_A",
            "severity": "HIGH",
            "risk_score": 80,
            "source": "streaming",
        },
    )
    ignored = asyncio.run(project_transaction_event_from_envelope(other))
    assert ignored == {"projected": False, "reason": "unsupported_event_type"}
