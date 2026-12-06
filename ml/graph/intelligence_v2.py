"""
AEGIS — Graph Intelligence V2 (Structural & Reciprocity-Calibrated Graph Engine)

Fixes concrete V1 graph defects identified in docs/ML_ROOT_CAUSE_ANALYSIS.md:
1. Excludes 2-node reciprocal pairs (A <-> B) from `CIRCULAR_FUND_ROUTING`
   so ordinary bill splitters, refund loops, and family pools do not score 100.
2. Detects directed cycles strictly of length >= 3 (`A -> B -> ... -> A`).
3. Measures reciprocity & counterparty repeat ratios to discount legitimate
   merchant/payroll/bill-splitting hubs vs asymmetric one-way funneling.
4. Distinguishes **missing/sparse topology** (`in_deg + out_deg <= 2` or
   no multi-party spread) from genuine low-risk evidence, returning
   `topology_informative: bool` for Missing-Evidence-Aware Fusion V2.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import networkx as nx
import pandas as pd

from ml.features.config_loader import load_detection_thresholds
from ml.features.p0_signals import P0Config
from ml.fusion.evidence import EvidenceItem, EvidenceSeverity, EvidenceSourceType
from ml.graph.engine import FinancialGraphEngine, GraphContext


@dataclass
class GraphIntelligenceV2Result:
    account_id: str
    graph_risk_score: float = 0.0
    topology_informative: bool = False
    reciprocity_ratio: float = 0.0
    in_degree: int = 0
    out_degree: int = 0
    cycles_3plus: list[list[str]] = field(default_factory=list)
    shared_device_accounts: list[str] = field(default_factory=list)
    detected_patterns: list[dict[str, Any]] = field(default_factory=list)
    evidence_items: list[EvidenceItem] = field(default_factory=list)
    explanation: str = ""
    pagerank: float = 0.0
    local_clustering: float = 0.0


def _find_cycles_3plus(
    graph: nx.DiGraph,
    target: str,
    max_len: int = 5,
    max_count: int = 3,
    work_budget: int = 3000,
) -> list[list[str]]:
    """Find directed simple cycles of length >= 3 passing through `target`."""
    if target not in graph or graph.out_degree(target) == 0 or graph.in_degree(target) == 0:
        return []
    found: list[list[str]] = []
    expansions = 0

    def _dfs(curr: str, path: list[str], visited: set[str]) -> None:
        nonlocal expansions
        if len(path) > max_len or len(found) >= max_count:
            return
        for nbr in graph.successors(curr):
            if expansions >= work_budget:
                return
            expansions += 1
            # Strictly require cycle length >= 3 to exclude 2-node reciprocal A <-> B edges
            if nbr == target and len(path) >= 3:
                found.append(list(path))
                if len(found) >= max_count:
                    return
            elif nbr not in visited and len(path) < max_len:
                visited.add(nbr)
                path.append(nbr)
                _dfs(nbr, path, visited)
                path.pop()
                visited.remove(nbr)
                if len(found) >= max_count:
                    return

    _dfs(target, [target], {target})
    return found


class GraphIntelligenceV2:
    """Calibrated Graph Structural & Topology Engine V2."""

    def __init__(self):
        self._builder = FinancialGraphEngine()

    def build_context(
        self,
        df: pd.DataFrame,
        *,
        p0_config: Optional[P0Config] = None,
    ) -> dict[str, Any]:
        ctx = self._builder.build_context(df, p0_config=p0_config)
        G = ctx.graph
        try:
            pagerank = nx.pagerank(G, alpha=0.85, max_iter=50) if G.number_of_nodes() > 0 else {}
        except Exception:
            pagerank = {}
        try:
            clustering = nx.clustering(G.to_undirected()) if G.number_of_nodes() > 0 else {}
        except Exception:
            clustering = {}
        return {
            "graph_context": ctx,
            "pagerank": pagerank,
            "clustering": clustering,
            "p0_config": p0_config,
        }

    def analyze_account(
        self,
        account_id: str,
        df: Optional[pd.DataFrame] = None,
        v2_context: Optional[dict[str, Any]] = None,
        *,
        p0_config: Optional[P0Config] = None,
    ) -> GraphIntelligenceV2Result:
        if v2_context is None:
            if df is None or df.empty:
                return GraphIntelligenceV2Result(account_id=account_id)
            v2_context = self.build_context(df, p0_config=p0_config)

        cfg = p0_config or v2_context.get("p0_config") or P0Config()
        ctx: GraphContext = v2_context["graph_context"]
        G = ctx.graph
        if not G.has_node(account_id):
            return GraphIntelligenceV2Result(
                account_id=account_id,
                topology_informative=False,
                explanation="Account has no edges in the current transaction graph window (missing topology).",
            )

        in_edges = list(G.in_edges(account_id, data=True))
        out_edges = list(G.out_edges(account_id, data=True))
        in_deg = len(in_edges)
        out_deg = len(out_edges)

        senders = {str(u) for u, _, _ in in_edges if str(u) != account_id}
        receivers = {str(v) for _, v, _ in out_edges if str(v) != account_id}
        all_cp = senders.union(receivers)
        mutual_cp = senders.intersection(receivers)
        reciprocity = float(len(mutual_cp) / len(all_cp)) if all_cp else 0.0

        in_txs = sum(int(d.get("count", 0)) for _, _, d in in_edges)
        out_txs = sum(int(d.get("count", 0)) for _, _, d in out_edges)
        # Identify whether graph topology AND tx volume are sufficient (cold-start: tx_count < cold_start_min_tx)
        topology_informative = (in_txs + out_txs) >= cfg.cold_start_min_tx and (in_deg + out_deg) >= 3
        in_repeat_ratio = 1.0 - (in_deg / in_txs) if in_txs > 0 else 0.0
        out_repeat_ratio = 1.0 - (out_deg / out_txs) if out_txs > 0 else 0.0

        shared_dev: set[str] = set()
        for dev in ctx.account_devices.get(account_id, set()):
            shared_dev.update(ctx.device_accounts.get(dev, set()))
        shared_dev.discard(account_id)

        cycles_3plus = _find_cycles_3plus(G, account_id, max_len=5, max_count=3)

        detected: list[dict[str, Any]] = []
        evidence: list[EvidenceItem] = []
        risk = 0.0

        # 1. 3+ node laundering rings (immune to 2-node A<->B refund false positives)
        if cycles_3plus:
            pts = 45.0
            risk += pts
            detected.append({
                "pattern": "MULTI_HOP_CIRCULAR_RING",
                "description": f"Detected {len(cycles_3plus)} multi-hop (3+ accounts) closed laundering loop(s).",
                "severity": 0.90,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="cycle_3plus_ring",
                observed_value=" -> ".join(cycles_3plus[0]),
                expected_value="Acyclic or mutual 2-party only",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_Cycles3Plus",
                description=f"3+-hop circular routing detected: {' -> '.join(cycles_3plus[0])}.",
            ))

        # 2. Asymmetric Fan-In / Fan-Out / Conduit (heavily discounted when reciprocity >= 0.35 or high repeat merchant)
        hub_discount = 0.35 if reciprocity >= 0.30 else (0.60 if max(in_repeat_ratio, out_repeat_ratio) >= 0.40 else 1.0)

        if in_deg >= 4 and out_deg <= 2 and in_repeat_ratio < 0.45:
            pts = round(35.0 * hub_discount, 1)
            risk += pts
            detected.append({
                "pattern": "ASYMMETRIC_FAN_IN",
                "description": f"Asymmetric fan-in: {in_deg} senders converging to {out_deg} outflows (reciprocity={reciprocity:.2f}).",
                "severity": 0.70,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="asymmetric_fan_in",
                observed_value=f"in={in_deg},out={out_deg}",
                expected_value="Balanced or repeat counterparties",
                severity=EvidenceSeverity.HIGH,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_FanIn",
                description=f"Asymmetric collection topology ({in_deg} unique senders -> {out_deg} receivers).",
            ))

        if out_deg >= 4 and in_deg <= 2 and reciprocity < 0.25:
            pts = round(35.0 * hub_discount, 1)
            risk += pts
            detected.append({
                "pattern": "ASYMMETRIC_FAN_OUT",
                "description": f"Asymmetric dispersal to {out_deg} recipients from {in_deg} source(s).",
                "severity": 0.70,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="asymmetric_fan_out",
                observed_value=f"in={in_deg},out={out_deg}",
                expected_value="Balanced spend topology",
                severity=EvidenceSeverity.HIGH,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_FanOut",
                description=f"Asymmetric dispersal hub ({in_deg} funding sources -> {out_deg} beneficiaries).",
            ))

        if in_deg >= 3 and out_deg >= 3 and reciprocity < 0.20:
            pts = round(45.0 * hub_discount, 1)
            risk += pts
            detected.append({
                "pattern": "NON_RECIPROCAL_CONDUIT",
                "description": f"One-way funnel conduit: {in_deg} senders -> {out_deg} distinct receivers (reciprocity={reciprocity:.2f}).",
                "severity": 0.85,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="non_reciprocal_conduit",
                observed_value=f"in={in_deg},out={out_deg},recip={reciprocity:.2f}",
                expected_value="High reciprocity or single-role account",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_Conduit",
                description=f"One-way conduit funnel bridging {in_deg} senders to {out_deg} distinct recipients.",
            ))

        # 3. Shared device cluster (requires >= 2 other accounts or pairing with another risk cue to curb 2-person family FPs)
        if len(shared_dev) >= 2 or (len(shared_dev) == 1 and risk > 0):
            pts = min(35.0, 15.0 + 10.0 * len(shared_dev))
            risk += pts
            detected.append({
                "pattern": "MULTI_ACCOUNT_DEVICE_CLUSTER",
                "description": f"Device fingerprint shared across {len(shared_dev) + 1} accounts.",
                "severity": 0.75,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="device_cluster",
                observed_value=len(shared_dev),
                expected_value="0-1 family sharing without other risk",
                severity=EvidenceSeverity.HIGH,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_DeviceCluster",
                description=f"Device shared with {len(shared_dev)} other accounts in cluster.",
            ))

        # 4. Shared IP farm (1h time-windowed public IPs, skipping private/CGNAT & NAT allowlist)
        ip_accs, ip_devs = ctx.shared_ip_accounts.get(account_id, (0, 0))
        if ip_accs >= cfg.shared_ip_min_accounts:
            pts = min(35.0, 15.0 + 5.0 * ip_accs)
            risk += pts
            detected.append({
                "pattern": "SHARED_IP_FARM",
                "description": f"Non-allowlisted public IP shared across {ip_accs} accounts within 1h (distinct devices={ip_devs}).",
                "severity": 0.78,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="shared_ip_accounts_1h",
                observed_value=ip_accs,
                expected_value=f"< {cfg.shared_ip_min_accounts} accounts per non-allowlisted public IP / 1h",
                severity=EvidenceSeverity.HIGH,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_SharedIPFarm",
                description=f"Public IP shared across {ip_accs} accounts in 1h window (distinct devices={ip_devs}).",
            ))

        # 5. P1 F6 Co-Beneficiary Syndicate
        tcfg = load_detection_thresholds()
        p1_p2 = ctx.p1_p2_context or {}
        min_ben = int(tcfg.get("co_beneficiary_min_senders", 5))
        _, ben_indeg, _ = p1_p2.get("beneficiary_map", {}).get(account_id, (0, 0, 0.0))
        if ben_indeg >= min_ben:
            pts = 35.0
            risk += pts
            detected.append({
                "pattern": "CO_BENEFICIARY_CONCENTRATION",
                "description": f"{ben_indeg} distinct senders routing funds to shared external beneficiary",
                "severity": 0.80,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="beneficiary_in_degree",
                observed_value=ben_indeg,
                expected_value=f"< {min_ben} senders per beneficiary",
                severity=EvidenceSeverity.HIGH,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_CoBeneficiary",
                description=f"{ben_indeg} senders converging onto common external beneficiary endpoint.",
            ))

        # 6. P1 F13 Directed Peel Chain (depth >= 3 within 6h, decay 0.85..0.98)
        min_peel = int(tcfg.get("peel_chain_min_hops", 3))
        peel_depth, peel_cons = p1_p2.get("peel_chain_map", {}).get(account_id, (0, 0.0))
        if peel_depth >= min_peel:
            pts = 40.0
            risk += pts
            detected.append({
                "pattern": "PEEL_CHAIN_DETECTED",
                "description": f"Split-hop peel chain depth={peel_depth} in 6h (mean hop ratio={peel_cons:.3f})",
                "severity": 0.85,
            })
            evidence.append(EvidenceItem(
                source_type=EvidenceSourceType.GRAPH_TOPOLOGY,
                source_record=account_id,
                entity_id=account_id,
                feature="peel_chain_depth_6h",
                observed_value=peel_depth,
                expected_value="No monotonic slight-decay forwarding chains",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=pts,
                rule_or_model="GraphIntelligenceV2_PeelChain",
                description=f"Directed {peel_depth}-hop peel chain detected within 6h.",
            ))

        # 7. Payroll Whitelist Pattern Notice (when inbound=0 & repeat dispersal without risk)
        # M9: the heuristic notice is suppressed when an ASYMMETRIC_FAN_OUT alert already fired;
        # a one-way funnel must not simultaneously be labelled legitimate payroll. The explicit
        # operator allowlist below is authoritative and still wipes the risk/patterns.
        payroll_wl = {str(x).strip() for x in (tcfg.get("payroll_allowlist", []) or []) if str(x).strip()}
        fan_out_fired = any(p["pattern"] == "ASYMMETRIC_FAN_OUT" for p in detected)
        payroll_heuristic = (
            in_deg == 0
            and out_deg >= 4
            and out_repeat_ratio >= 0.40
            and len(shared_dev) == 0
            and ip_accs == 0
            and peel_depth == 0
            and not fan_out_fired
        )
        if account_id in payroll_wl or payroll_heuristic:
            if account_id in payroll_wl:
                risk = 0.0
                detected = []
            detected.append({
                "pattern": "LEGITIMATE_PAYROLL_PATTERN",
                "description": "High repeat outbound dispersal with zero inflows/passthrough consistent with payroll",
                "severity": 0.0,
            })

        final_risk = min(100.0, round(risk, 1))
        pr_val = float(v2_context["pagerank"].get(account_id, 0.0))
        clust_val = float(v2_context["clustering"].get(account_id, 0.0))

        summary_bits = [f"in_deg={in_deg}", f"out_deg={out_deg}", f"reciprocity={reciprocity:.2f}", f"3+_cycles={len(cycles_3plus)}"]
        if not topology_informative:
            expl = f"Sparse local topology ({', '.join(summary_bits)}); graph signal is uninformative / low coverage."
        elif detected:
            expl = f"Structural patterns flagged: {', '.join(d['pattern'] for d in detected)} ({', '.join(summary_bits)})."
        else:
            expl = f"Ordinary local topology ({', '.join(summary_bits)}); high reciprocity or balanced flow."

        return GraphIntelligenceV2Result(
            account_id=account_id,
            graph_risk_score=final_risk,
            topology_informative=topology_informative,
            reciprocity_ratio=round(reciprocity, 4),
            in_degree=in_deg,
            out_degree=out_deg,
            cycles_3plus=cycles_3plus,
            shared_device_accounts=sorted(shared_dev),
            detected_patterns=detected,
            evidence_items=evidence,
            explanation=expl,
            pagerank=round(pr_val, 6),
            local_clustering=round(clust_val, 4),
        )
