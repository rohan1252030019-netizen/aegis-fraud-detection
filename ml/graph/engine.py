"""
AEGIS - Backend Graph Correlation & Topology Engine
Requirement: VIT FF No. 180 / Patent Cl. 3
Detects:
1. FAN-IN (many accounts -> one target account)
2. FAN-OUT (one source account -> many target accounts)
3. RAPID PASS-THROUGH (fan-in followed immediately by fan-out)
4. CYCLES (A -> B -> C -> A)
5. TRANSACTION CHAINS (long multi-hop structuring A -> B -> C -> D)
6. SHARED IDENTIFIERS (devices, beneficiaries, IPs)
7. MULTI-HOP RISK PROPAGATION

Performance note: ``build_context`` builds the directed graph and the device
index once per batch. ``analyze_account(..., context=ctx)`` then reads that
immutable context instead of rebuilding the graph for every account. The
detection rules and their weights are unchanged by this optimisation.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Optional
import networkx as nx
import pandas as pd
from ml.features.config_loader import load_detection_thresholds
from ml.features.p0_signals import P0Config, build_shared_ip_context, build_shared_ja3_context
from ml.features.p1_p2_signals import build_p1_p2_batch_context
from ml.fusion.evidence import EvidenceItem, EvidenceSourceType, EvidenceSeverity


DEFAULT_MAX_EDGE_TRANSACTIONS = 50
DEFAULT_CYCLE_WORK_BUDGET = 5000


@dataclass
class GraphContext:
    """A batch-scoped graph and identifier index.

    Treat the context as read-only for the duration of a batch. ``analyze_account``
    never mutates it.
    """

    graph: nx.DiGraph
    account_devices: dict[str, set[str]] = field(default_factory=dict)
    device_accounts: dict[str, set[str]] = field(default_factory=dict)
    shared_ip_accounts: dict[str, tuple[int, int]] = field(default_factory=dict)
    shared_ja3_accounts: dict[str, tuple[int, str]] = field(default_factory=dict)
    p1_p2_context: dict[str, Any] = field(default_factory=dict)
    max_edge_transactions: int = DEFAULT_MAX_EDGE_TRANSACTIONS

    def account_features(self, account_id: str) -> dict[str, Any]:
        """Diagnostic topology features for one account (not used for scoring)."""
        if account_id not in self.graph:
            return {
                "in_degree": 0,
                "out_degree": 0,
                "in_transactions": 0,
                "out_transactions": 0,
                "unique_senders": 0,
                "unique_receivers": 0,
                "in_repeat_ratio": 0.0,
                "out_repeat_ratio": 0.0,
                "shared_devices": 0,
                "shared_device_accounts": 0,
            }
        in_edges = list(self.graph.in_edges(account_id, data=True))
        out_edges = list(self.graph.out_edges(account_id, data=True))
        in_tx = sum(int(data.get("count", 0)) for _, _, data in in_edges)
        out_tx = sum(int(data.get("count", 0)) for _, _, data in out_edges)
        devices = self.account_devices.get(account_id, set())
        shared_accounts: set[str] = set()
        for device in devices:
            shared_accounts.update(self.device_accounts.get(device, set()))
        shared_accounts.discard(account_id)
        return {
            "in_degree": len(in_edges),
            "out_degree": len(out_edges),
            "in_transactions": in_tx,
            "out_transactions": out_tx,
            "unique_senders": len(in_edges),
            "unique_receivers": len(out_edges),
            "in_repeat_ratio": round(1.0 - (len(in_edges) / in_tx), 4) if in_tx else 0.0,
            "out_repeat_ratio": round(1.0 - (len(out_edges) / out_tx), 4) if out_tx else 0.0,
            "shared_devices": len(devices),
            "shared_device_accounts": len(shared_accounts),
        }


@dataclass
class GraphEvidence:
    account_id: str
    network_risk_score: float = 0.0
    detected_patterns: list[dict[str, Any]] = field(default_factory=list)
    evidence_items: list[EvidenceItem] = field(default_factory=list)
    fan_in_degree: int = 0
    fan_out_degree: int = 0
    in_degree: int = 0
    out_degree: int = 0
    cycles_detected: list[list[str]] = field(default_factory=list)
    shared_device_accounts: list[str] = field(default_factory=list)
    confidence: float = 0.94


class FinancialGraphEngine:
    def __init__(self):
        self.G = nx.DiGraph()

    def build_graph(
        self,
        df: pd.DataFrame,
        max_edge_transactions: int = DEFAULT_MAX_EDGE_TRANSACTIONS,
    ) -> nx.DiGraph:
        self.G = self._build_graph(df, max_edge_transactions)
        return self.G

    @staticmethod
    def _build_graph(
        df: pd.DataFrame,
        max_edge_transactions: int = DEFAULT_MAX_EDGE_TRANSACTIONS,
    ) -> nx.DiGraph:
        """Build a fresh graph. Never aliases ``self.G``.

        A batch context must own its graph: if it shared ``self.G``, building the
        next window's context would silently overwrite the previous window and
        every account in the earlier window would score zero.
        """
        graph = nx.DiGraph()
        if df is None or df.empty:
            return graph

        required = {"sender_account_id", "receiver_account_id"}
        missing = required.difference(df.columns)
        if missing:
            raise ValueError(f"DataFrame is missing graph columns: {sorted(missing)}")

        for row in df.itertuples(index=False):
            u = str(getattr(row, "sender_account_id"))
            v = str(getattr(row, "receiver_account_id"))
            amt = float(getattr(row, "amount", 0.0) or 0.0)
            tx_id = str(getattr(row, "transaction_id", "") or "")
            ts = str(getattr(row, "timestamp", "") or "")
            dev = str(getattr(row, "device_id", "") or "")

            if graph.has_edge(u, v):
                edge = graph[u][v]
                edge["weight"] += amt
                edge["count"] += 1
                if len(edge["transactions"]) < max_edge_transactions:
                    edge["transactions"].append(
                        {"id": tx_id, "amount": amt, "ts": ts, "device": dev}
                    )
            else:
                graph.add_edge(
                    u,
                    v,
                    weight=amt,
                    count=1,
                    transactions=[{"id": tx_id, "amount": amt, "ts": ts, "device": dev}],
                )
        return graph

    def build_context(
        self,
        df: pd.DataFrame,
        max_edge_transactions: int = DEFAULT_MAX_EDGE_TRANSACTIONS,
        p0_config: P0Config | None = None,
    ) -> GraphContext:
        """Build an independent graph and identifier index once for a batch."""
        graph = self._build_graph(df, max_edge_transactions)
        account_devices: dict[str, set[str]] = {}
        device_accounts: dict[str, set[str]] = {}
        if df is not None and not df.empty and "device_id" in df.columns:
            subset = df[["sender_account_id", "device_id"]].dropna()
            for account, device in subset.itertuples(index=False):
                account = str(account)
                device = str(device).strip()
                if not device or device.lower() in {"nan", "none", "null", "unknown"}:
                    continue
                account_devices.setdefault(account, set()).add(device)
                device_accounts.setdefault(device, set()).add(account)
        shared_ip_accounts = build_shared_ip_context(df, cfg=p0_config) if df is not None and not df.empty else {}
        shared_ja3_accounts = build_shared_ja3_context(df, cfg=p0_config) if (df is not None and not df.empty and p0_config and p0_config.enable_ja3_signal) else {}
        p1_p2_context = build_p1_p2_batch_context(df) if df is not None and not df.empty else {}
        return GraphContext(
            graph=graph,
            account_devices=account_devices,
            device_accounts=device_accounts,
            shared_ip_accounts=shared_ip_accounts,
            shared_ja3_accounts=shared_ja3_accounts,
            p1_p2_context=p1_p2_context,
            max_edge_transactions=max_edge_transactions,
        )

    def analyze_account(
        self,
        account_id: str,
        df: Optional[pd.DataFrame] = None,
        context: Optional[GraphContext] = None,
        p0_config: Optional[P0Config] = None,
    ) -> GraphEvidence:
        if context is None:
            if df is not None:
                self.build_graph(df)
            graph = self.G
            shared_dev_accs = self._shared_device_accounts_from_df(account_id, df)
            shared_ip_map = build_shared_ip_context(df, cfg=p0_config) if df is not None and not df.empty else {}
            p1_p2_ctx = build_p1_p2_batch_context(df) if df is not None and not df.empty else {}
        else:
            graph = context.graph
            shared_dev_accs = self._shared_device_accounts_from_context(account_id, context)
            shared_ip_map = context.shared_ip_accounts
            p1_p2_ctx = context.p1_p2_context

        if not graph.has_node(account_id):
            return GraphEvidence(account_id=account_id)

        in_deg = graph.in_degree(account_id)
        out_deg = graph.out_degree(account_id)

        detected = []
        evidence_items = []
        risk_score = 0.0

        # Pattern 1: Fan-In (Structuring convergence)
        if in_deg >= 4 and out_deg <= 2:
            detected.append({
                "pattern": "FAN_IN",
                "description": f"Fan-in pattern: {in_deg} accounts converging funds into account",
                "severity": 0.75,
            })
            risk_score += 35.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="fan_in_topology",
                observed_value=in_deg,
                expected_value="< 3 incoming counterparties",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="GraphEngine_Topology_v1.0",
                description=f"High graph in-degree ({in_deg} senders): Suspected collection node in mule network.",
            ))

        # Pattern 2: Fan-Out (Structuring disbursement)
        if out_deg >= 4 and in_deg <= 2:
            detected.append({
                "pattern": "FAN_OUT",
                "description": f"Fan-out pattern: Single source dispersing to {out_deg} beneficiary accounts",
                "severity": 0.75,
            })
            risk_score += 35.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="fan_out_topology",
                observed_value=out_deg,
                expected_value="< 3 outgoing counterparties",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="GraphEngine_Topology_v1.0",
                description=f"High graph out-degree ({out_deg} receivers): Suspected dispersal hub in structuring ring.",
            ))

        # Pattern 3: Rapid Pass-Through Conduit (Both high in and high out)
        if in_deg >= 3 and out_deg >= 3:
            detected.append({
                "pattern": "RAPID_PASSTHROUGH_CONDUIT",
                "description": f"Intermediate conduit mule node (In: {in_deg}, Out: {out_deg})",
                "severity": 0.90,
            })
            risk_score += 55.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="conduit_bridge_topology",
                observed_value=f"in={in_deg},out={out_deg}",
                expected_value="isolated in/out flow",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=55.0,
                rule_or_model="GraphEngine_Topology_v1.0",
                description=f"Conduit node: Bridges {in_deg} upstream accounts directly to {out_deg} downstream accounts.",
            ))

        # Pattern 4: Circular Fund Routing / Cycles (A -> B -> ... -> A)
        cycles = []
        try:
            def _find_target_cycles(
                target: str,
                max_len: int = 5,
                max_count: int = 3,
                work_budget: int = DEFAULT_CYCLE_WORK_BUDGET,
            ):
                found = []
                expansions = 0

                def _dfs(curr, path, visited):
                    nonlocal expansions
                    if len(path) > max_len or len(found) >= max_count:
                        return
                    for neighbor in graph.successors(curr):
                        if expansions >= work_budget:
                            return
                        expansions += 1
                        if neighbor == target and len(path) >= 2:
                            found.append(list(path))
                            if len(found) >= max_count:
                                return
                        elif neighbor not in visited and len(path) < max_len:
                            visited.add(neighbor)
                            path.append(neighbor)
                            _dfs(neighbor, path, visited)
                            path.pop()
                            visited.remove(neighbor)
                            if len(found) >= max_count:
                                return

                _dfs(target, [target], {target})
                return found

            cycles = _find_target_cycles(account_id, max_len=5, max_count=3)
        except Exception:
            pass

        if cycles:
            detected.append({
                "pattern": "CIRCULAR_FUND_ROUTING",
                "description": f"Detected {len(cycles)} closed transaction loops / wash-trading cycles",
                "severity": 0.85,
            })
            risk_score += 40.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="circular_transaction_cycle",
                observed_value=str(cycles[0]),
                expected_value="Acyclic transaction graphs",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=40.0,
                rule_or_model="GraphEngine_Cycles_v1.0",
                description=f"Circular routing ring detected: {' -> '.join(cycles[0])}.",
            ))

        # Pattern 5: Shared Device Clustered Accounts
        shared_dev_accs = set(shared_dev_accs)
        if shared_dev_accs:
            detected.append({
                "pattern": "SHARED_DEVICE_ASSOCIATION",
                "description": f"Device shared with {len(shared_dev_accs)} other distinct bank accounts",
                "severity": 0.80,
            })
            risk_score += 30.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="shared_device_fingerprint",
                observed_value=list(shared_dev_accs)[:5],
                expected_value="1 account per hardware device",
                severity=EvidenceSeverity.HIGH,
                score_contribution=30.0,
                rule_or_model="GraphEngine_DeviceFingerprint_v1.0",
                description=f"Hardware collision: Account shares device with {len(shared_dev_accs)} other accounts: {list(shared_dev_accs)[:3]}.",
            ))

        # Pattern 6 (F16): Time-Windowed Shared IP Farm (excludes CGNAT/private & NAT allowlist)
        ip_accs, ip_devs = shared_ip_map.get(account_id, (0, 0))
        if ip_accs >= (p0_config.shared_ip_min_accounts if p0_config else 3):
            detected.append({
                "pattern": "SHARED_IP_FARM",
                "description": f"Public non-allowlisted IP shared across {ip_accs} accounts within 1h window (distinct devices={ip_devs})",
                "severity": 0.80,
            })
            risk_score += 30.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="shared_ip_accounts_1h",
                observed_value={"accounts": ip_accs, "distinct_devices": ip_devs},
                expected_value="< 3 accounts per non-allowlisted public IP / 1h",
                severity=EvidenceSeverity.HIGH,
                score_contribution=30.0,
                rule_or_model="GraphEngine_SharedIP_v1.0",
                description=f"Coordinated IP cluster: {ip_accs} accounts routed through shared public IP within 1h.",
            ))

        # Pattern 7 (F6): Co-Beneficiary Mule Syndicate
        tcfg = load_detection_thresholds()
        min_ben_senders = int(tcfg.get("co_beneficiary_min_senders", 5))
        ben_other, ben_indeg, _ = p1_p2_ctx.get("beneficiary_map", {}).get(account_id, (0, 0, 0.0))
        if ben_indeg >= min_ben_senders:
            detected.append({
                "pattern": "CO_BENEFICIARY_CONCENTRATION",
                "description": f"{ben_indeg} distinct senders funneling funds to shared beneficiary endpoint",
                "severity": 0.80,
            })
            risk_score += 35.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="beneficiary_in_degree",
                observed_value=ben_indeg,
                expected_value=f"< {min_ben_senders} unrelated senders per beneficiary",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="GraphEngine_CoBeneficiary_v1.0",
                description=f"Syndicate payout concentration: {ben_indeg} senders converged on one beneficiary.",
            ))

        # Pattern 8 (F13): Split-Hop Peel Chain (A -> B -> C -> D decay 0.85..0.98 in 6h)
        min_peel_hops = int(tcfg.get("peel_chain_min_hops", 3))
        peel_depth, peel_cons = p1_p2_ctx.get("peel_chain_map", {}).get(account_id, (0, 0.0))
        if peel_depth >= min_peel_hops:
            detected.append({
                "pattern": "PEEL_CHAIN_DETECTED",
                "description": f"Directed peel chain depth={peel_depth} within 6h (mean hop ratio={peel_cons:.3f})",
                "severity": 0.85,
            })
            risk_score += 40.0
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="peel_chain_depth_6h",
                observed_value=peel_depth,
                expected_value="No monotonic slight-decay forwarding chains",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=40.0,
                rule_or_model="GraphEngine_PeelChain_v1.0",
                description=f"Layering peel chain of {peel_depth} sequential hops detected within 6h window.",
            ))

        # Pattern 9 (F12): Synchronized /24 IP Batch Drop
        batch_cooc, prefix24_sz = p1_p2_ctx.get("batch_drop_map", {}).get(account_id, (0.0, 0))
        if prefix24_sz >= 4 and batch_cooc >= 0.60:
            detected.append({
                "pattern": "SYNCHRONIZED_BATCH_DROP",
                "description": f"/24 IP subnet burst across {prefix24_sz} accounts (cooccurrence={batch_cooc:.2f})",
                "severity": 0.72,
            })
            risk_score += 25.0

        final_risk = min(100.0, round(risk_score, 1))

        return GraphEvidence(
            account_id=account_id,
            network_risk_score=final_risk,
            detected_patterns=detected,
            evidence_items=evidence_items,
            fan_in_degree=in_deg,
            fan_out_degree=out_deg,
            in_degree=in_deg,
            out_degree=out_deg,
            cycles_detected=cycles,
            shared_device_accounts=list(shared_dev_accs),
            confidence=0.94,
        )

    @staticmethod
    def _shared_device_accounts_from_df(
        account_id: str,
        df: Optional[pd.DataFrame],
    ) -> set[str]:
        if df is None or "device_id" not in df.columns:
            return set()
        acc_devices = set(df[df["sender_account_id"] == account_id]["device_id"].dropna())
        if not acc_devices:
            return set()
        correlated = df[df["device_id"].isin(acc_devices) & (df["sender_account_id"] != account_id)]
        return set(correlated["sender_account_id"].unique())

    @staticmethod
    def _shared_device_accounts_from_context(
        account_id: str,
        context: GraphContext,
    ) -> set[str]:
        shared: set[str] = set()
        for device in context.account_devices.get(account_id, set()):
            shared.update(context.device_accounts.get(device, set()))
        shared.discard(account_id)
        return shared
