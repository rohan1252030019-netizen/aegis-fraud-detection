"""AEGIS — Background XRPL Ledger Ingestion, Cursor Persistence & XRPL-Primary Scoring Service."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any, Mapping
from uuid import UUID
import uuid

import pandas as pd
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
import app.db.database as db_mod
from app.events.lifecycle import emit_alert_raised, emit_case_opened
from app.models.audit import Alert, Case, IngestionJob
from app.models.xrpl import XrplAccountCursor
from app.services.ingestion import (
    apply_investigation_risk_to_account,
    persist_transactions,
    select_analysis_accounts,
    upsert_accounts,
)
from app.services.investigation_store import persist_investigation
from app.services.pipeline_orchestrator import AegisPipelineOrchestrator, pipeline_orchestrator
from app.services.transaction_loader import load_account_subgraph_transactions
from ml.features.p0_signals import P0Config
from ml.fusion.engine_v2 import LayerEvidenceInput
from ml.fusion.evidence import LayerScore, UnifiedRiskProfile
from ml.ingestion.xrpl_adapter import (
    DEFAULT_CONVERSION_RATES_TO_XRP,
    XrplAdapterConfig,
    XrplIngestionAdapter,
)

logger = logging.getLogger("aegis.xrpl")


def _parse_json_map(raw: str | dict | None) -> dict[str, str]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        pass
    return {}


def _parse_rate_map(raw: str | dict | None) -> dict[str, Decimal]:
    rates = dict(DEFAULT_CONVERSION_RATES_TO_XRP)
    parsed = _parse_json_map(raw)
    for k, v in parsed.items():
        try:
            d_val = Decimal(str(v))
            if d_val > 0:
                rates[k.strip().upper()] = d_val
        except Exception:
            continue
    return rates


def score_xrpl_account(
    account_id: str,
    df: pd.DataFrame,
    *,
    orch: AegisPipelineOrchestrator | None = None,
    graph_v2_context: dict[str, Any] | None = None,
    p0_config: P0Config | None = None,
    org_id: str | None = None,
) -> dict[str, Any]:
    """Score an XRPL account keeping Temporal + Graph Intelligence PRIMARY and flagging Champion ML separately.

    Does not modify any existing ML engine: calls Temporal, GraphV2, Behavioral, ThreatMemory, Champion,
    and EvidenceFusionV2 cleanly, preventing missing device/IP/location/balance columns on XRPL records
    from triggering false ABSTAIN_HUMAN_REVIEW decisions when >= 3 transactions exist.
    """
    engine = orch or pipeline_orchestrator
    cfg = p0_config or engine._build_p0_config()

    temp_ev = engine.temporal_engine.analyze_account(account_id, df, p0_config=cfg)
    g2_res = engine.graph_v2.analyze_account(account_id, df, v2_context=graph_v2_context, p0_config=cfg)
    behav_ev = engine.behavioral_detector.assess_account(account_id, df)
    champ_pred = engine.champion_detector.predict_account(account_id, df)

    acc_txs_count = int(
        len(
            df[
                (df["sender_account_id"].astype(str) == account_id)
                | (df["receiver_account_id"].astype(str) == account_id)
            ]
        )
    ) if not df.empty else 0

    sig_vec = list(behav_ev.feature_vector) if hasattr(behav_ev, "feature_vector") else [0.0] * 8
    t_matches = engine.threat_memory.search_similar_patterns(sig_vec, top_k=3, org_id=org_id) if len(sig_vec) == 8 else []
    hist_score = max([float(m["historical_risk"]) for m in t_matches], default=0.0)

    # Combine Temporal + Graph V2 as PRIMARY domain anchor for XRPL payments
    t_score = float(temp_ev.temporal_score)
    g_score = float(g2_res.graph_risk_score)
    t_inf = bool(temp_ev.informative)
    g_inf = bool(g2_res.topology_informative)

    if t_inf and g_inf:
        xrpl_primary_score = round(0.55 * max(t_score, g_score) + 0.45 * ((t_score + g_score) / 2.0), 2)
        xrpl_primary_inf = True
    elif t_inf:
        xrpl_primary_score = round(t_score, 2)
        xrpl_primary_inf = True
    elif g_inf:
        xrpl_primary_score = round(g_score, 2)
        xrpl_primary_inf = True
    else:
        xrpl_primary_score = round(max(t_score, g_score), 2)
        xrpl_primary_inf = False

    insufficient_evidence = not xrpl_primary_inf
    primary_layer = LayerEvidenceInput(
        layer_name="xrpl_temporal_graph_primary",
        score=xrpl_primary_score,
        available=True,
        informative=xrpl_primary_inf,
        confidence=0.90 if xrpl_primary_inf else 0.40,
        reason=(
            f"XRPL primary temporal={t_score:.1f} (inf={t_inf}), graph_v2={g_score:.1f} (inf={g_inf})"
        ),
    )
    supporting_layers = [
        LayerEvidenceInput(
            layer_name="behavioral_iforest",
            score=behav_ev.behavioral_score,
            available=not behav_ev.degraded,
            informative=not behav_ev.degraded and acc_txs_count >= cfg.cold_start_min_tx,
            confidence=0.75 if (not behav_ev.degraded and acc_txs_count >= cfg.cold_start_min_tx) else 0.40,
        ),
        LayerEvidenceInput(
            layer_name="threat_memory",
            score=hist_score,
            available=True,
            informative=bool(t_matches),
            confidence=0.80 if t_matches else 0.40,
        ),
    ]

    f2_decision = engine.fusion_v2.fuse_with_supporting_intelligence(
        account_id,
        primary_layer=primary_layer,
        supporting_layers=supporting_layers,
        insufficient_evidence=insufficient_evidence,
    )

    comp = float(f2_decision.composite_risk_score)
    if comp >= 80.0:
        r_lvl = "CRITICAL"
    elif comp >= 60.0:
        r_lvl = "HIGH"
    elif comp >= 30.0:
        r_lvl = "MEDIUM"
    else:
        r_lvl = "LOW"

    reason_codes: list[str] = []
    for code in list(temp_ev.reason_codes or []) + [str(p.get("pattern", "")) for p in g2_res.detected_patterns]:
        if code and code not in reason_codes:
            reason_codes.append(code)
    if insufficient_evidence and "COLD_START_UNINFORMATIVE" not in reason_codes:
        reason_codes.append("COLD_START_UNINFORMATIVE")

    all_evidence = list(temp_ev.evidence_items) + list(g2_res.evidence_items)
    summary = (
        f"XRPL international payment evaluation for {account_id}: primary Temporal+Graph score "
        f"{comp}/100 ({f2_decision.abstention_state}). "
        f"Supervised non-XRPL advisory score={champ_pred.risk_score}/100."
    )

    layer_scores = {
        "temporal": LayerScore(
            source="temporal",
            score=t_score,
            confidence=0.90 if t_inf else 0.40,
            weight=0.50,
            model_version="temporal-rules-v1",
            evidence_count=len(temp_ev.evidence_items),
            summary="XRPL primary temporal velocity & passthrough analysis",
            available=True,
            effective_weight=float(f2_decision.layer_weights.get("xrpl_temporal_graph_primary", 0.50)),
            contribution=round(t_score * 0.50, 2),
        ),
        "behavioral": LayerScore(
            source="behavioral",
            score=float(behav_ev.behavioral_score),
            confidence=0.75 if not behav_ev.degraded else 0.40,
            weight=float(f2_decision.layer_weights.get("behavioral_iforest", 0.20)),
            model_version="behavioral-iforest-v1",
            evidence_count=len(getattr(behav_ev, "evidence_items", []) or []),
            summary="Supporting behavioral anomaly layer (missing device/IP/balance handled gracefully)",
            available=not behav_ev.degraded,
            effective_weight=float(f2_decision.layer_weights.get("behavioral_iforest", 0.20)),
            contribution=round(float(behav_ev.behavioral_score) * 0.20, 2),
        ),
        "graph": LayerScore(
            source="graph",
            score=g_score,
            confidence=0.90 if g_inf else 0.40,
            weight=0.50,
            model_version="graph-v2",
            evidence_count=len(g2_res.evidence_items),
            summary="XRPL primary topological flow, fan-in/fan-out, and cycle detection",
            available=True,
            effective_weight=float(f2_decision.layer_weights.get("xrpl_temporal_graph_primary", 0.50)),
            contribution=round(g_score * 0.50, 2),
        ),
    }

    coverage_val = round(sum(1 for lyr in [primary_layer, *supporting_layers] if lyr.informative) / 3.0, 2)
    profile = UnifiedRiskProfile(
        account_id=account_id,
        composite_score=comp,
        risk_level=r_lvl,
        classification="SUSPECT_MULE" if comp >= 60.0 else "NORMAL",
        confidence=0.90 if xrpl_primary_inf else 0.40,
        confidence_factors={"temporal_graph_primary": 0.90 if xrpl_primary_inf else 0.40, "layer_coverage": coverage_val},
        confidence_explanation=summary,
        layer_scores=layer_scores,
        evidence_items=all_evidence,
        threat_memory_matches=t_matches,
        layer_coverage=coverage_val,
        engine_disagreement=f2_decision.disagreement_std,
        score_type="XRPL_TEMPORAL_GRAPH_INDEX",
        calibration_status="RULE_AND_TOPOLOGY_ANCHORED",
    )
    risk_profile_dict = profile.to_dict()
    risk_profile_dict["temporal_score"] = t_score
    risk_profile_dict["behavioral_score"] = float(behav_ev.behavioral_score)
    risk_profile_dict["graph_score"] = g_score

    champ_dataset = (
        (champ_pred.model_name or "supervised_v2")
        if champ_pred.degraded
        else (engine.champion_detector.meta.get("training") or {}).get("dataset_name", "non_xrpl_domain")
    )

    intelligence_v2_payload = {
        "active_primary_model": "XRPL_TemporalAndGraph_Primary",
        "model_version": "xrpl-adapter-v1",
        "validation_status": "TEMPORAL_GRAPH_PRIMARY",
        "dataset_provenance": "xrpl_ledger_payments",
        "calibration_status": "RULE_AND_TOPOLOGY_ANCHORED",
        "score_type": "XRPL_TEMPORAL_GRAPH_INDEX",
        "composite_v2_score": f2_decision.composite_risk_score,
        "fusion_strategy": f2_decision.fusion_strategy,
        "evidence_states": f2_decision.layer_states,
        "evidence_weights": f2_decision.layer_weights,
        "missing_layers": f2_decision.missing_layers,
        "contradictory_evidence": f2_decision.contradictory_evidence,
        "disagreement_std": f2_decision.disagreement_std,
        "uncertainty": f2_decision.uncertainty,
        "abstention_state": f2_decision.abstention_state,
        "human_review_recommended": f2_decision.human_review_recommended,
        "human_review_reason": f2_decision.human_review_reason,
        "ood_detected": False,
        "ood_score": 0.0,
        "reason_codes": reason_codes,
        "xrpl_domain_scoring": {
            "primary_signal_source": "TEMPORAL_AND_GRAPH_PRIMARY",
            "supervised_advisory_score": champ_pred.risk_score,
            "supervised_advisory_flag": "NON_XRPL_SUPERVISED_ADVISORY",
            "supervised_training_dataset": champ_dataset,
            "supervised_ood_detected": champ_pred.ood_detected,
            "optional_telemetry_absent": ["device_id", "ip_address", "location", "account_balance"],
        },
        "graph_v2_explanation": g2_res.explanation,
        "supporting_summary": f2_decision.supporting_summary,
    }

    return {
        "account_id": account_id,
        "risk_profile": risk_profile_dict,
        "intelligence_v2": intelligence_v2_payload,
        "temporal_evidence": {
            "score": t_score,
            "patterns": temp_ev.detected_patterns,
        },
        "behavioral_evidence": {
            "score": float(behav_ev.behavioral_score),
            "degraded": behav_ev.degraded,
        },
        "graph_evidence": {
            "score": g_score,
            "patterns": g2_res.detected_patterns,
            "cycles": g2_res.cycles_3plus,
        },
        "explainability": {
            "reason_codes": reason_codes,
            "top_drivers": champ_pred.shap_drivers,
            "xrpl_primary_note": "Scored primarily via Temporal Rules + GraphV2; non-XRPL supervised score flagged separately.",
        },
        "dossier_status": "PENDING_REVIEW" if f2_decision.abstention_state == "ABSTAIN_HUMAN_REVIEW" else "VERIFIED",
        "threat_memory_matches": t_matches,
        "pipeline_trace": [
            {"stage": "XRPL_TEMPORAL_AND_GRAPH_PRIMARY", "status": "COMPLETED", "score": xrpl_primary_score},
            {"stage": "NON_XRPL_SUPERVISED_ADVISORY", "status": "FLAGGED", "score": champ_pred.risk_score},
        ],
        "total_execution_ms": 0.0,
    }


class XrplIngestionService:
    """Manages lifecycle, DB cursors, background poll/subscribe loop, and scoring for XRPL ingestion."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._lock = asyncio.Lock()
        self._org_id: UUID | None = None
        self._active_config: XrplAdapterConfig | None = None
        self._poll_interval_seconds: float = float(settings.XRPL_POLL_INTERVAL_SECONDS)
        self._alert_threshold: float = float(settings.XRPL_ALERT_RISK_THRESHOLD)
        self._case_threshold: float = float(settings.XRPL_CASE_RISK_THRESHOLD)
        self._metrics: dict[str, Any] = self._empty_metrics()

    @staticmethod
    def _empty_metrics() -> dict[str, Any]:
        return {
            "polls_completed": 0,
            "txs_fetched": 0,
            "txs_persisted": 0,
            "txs_skipped_duplicate": 0,
            "events_emitted": 0,
            "skipped_non_xrp": 0,
            "accounts_scored": 0,
            "accounts_abstained": 0,
            "alerts_created": 0,
            "cases_created": 0,
            "rate_limit_hits": 0,
            "reconnect_count": 0,
            "last_poll_at": None,
            "last_error": None,
        }

    def build_config(self, overrides: Mapping[str, Any] | None = None) -> XrplAdapterConfig:
        ov = dict(overrides or {})
        raw_accounts = ov.get("accounts", settings.XRPL_WATCH_ACCOUNTS)
        if isinstance(raw_accounts, str):
            accts = tuple(a.strip() for a in raw_accounts.split(",") if a.strip())
        else:
            accts = tuple(str(a).strip() for a in (raw_accounts or []) if str(a).strip())

        country_map = _parse_json_map(ov.get("account_country_map") or settings.XRPL_ACCOUNT_COUNTRY_MAP_JSON)
        rates = _parse_rate_map(ov.get("conversion_rates") or settings.XRPL_CONVERSION_RATES_JSON)

        return XrplAdapterConfig(
            network=str(ov.get("network") or settings.XRPL_NETWORK).strip().lower(),
            mode=str(ov.get("mode") or settings.XRPL_MODE).strip().lower(),
            accounts=accts,
            rpc_url=str(ov.get("rpc_url") or settings.XRPL_RPC_URL),
            ws_url=str(ov.get("ws_url") or settings.XRPL_WS_URL),
            currency_mode=str(ov.get("currency_mode") or settings.XRPL_CURRENCY_MODE).strip().lower(),
            reference_currency=str(ov.get("reference_currency") or settings.XRPL_REFERENCE_CURRENCY).strip().upper(),
            conversion_rates_to_reference=rates,
            account_country_map=country_map,
            backoff_base_sec=float(settings.XRPL_RECONNECT_BASE_SECONDS),
            backoff_max_sec=float(settings.XRPL_RECONNECT_MAX_SECONDS),
        )

    async def load_cursors(
        self,
        db: AsyncSession,
        org_id: UUID,
        network: str,
        accounts: tuple[str, ...],
    ) -> dict[str, tuple[int, Any]]:
        if not accounts:
            return {}
        stmt = select(XrplAccountCursor).where(
            XrplAccountCursor.org_id == org_id,
            XrplAccountCursor.network == network,
            XrplAccountCursor.xrpl_account.in_(list(accounts)),
        )
        rows = (await db.execute(stmt)).scalars().all()
        out: dict[str, tuple[int, Any]] = {}
        for row in rows:
            marker = None
            if row.marker_json:
                try:
                    marker = json.loads(row.marker_json)
                except Exception:
                    marker = row.marker_json
            out[row.xrpl_account] = (int(row.last_ledger_index or 0), marker)
        return out

    async def save_cursors(
        self,
        db: AsyncSession,
        org_id: UUID,
        network: str,
        cursors: Mapping[str, tuple[int, Any]],
    ) -> None:
        if not cursors:
            return
        stmt = select(XrplAccountCursor).where(
            XrplAccountCursor.org_id == org_id,
            XrplAccountCursor.network == network,
            XrplAccountCursor.xrpl_account.in_(list(cursors.keys())),
        )
        existing = {
            row.xrpl_account: row for row in (await db.execute(stmt)).scalars().all()
        }
        for acc, (ledger_idx, marker) in cursors.items():
            marker_str = json.dumps(marker) if marker is not None else None
            row = existing.get(acc)
            if row is None:
                db.add(
                    XrplAccountCursor(
                        org_id=org_id,
                        network=network,
                        xrpl_account=acc,
                        last_ledger_index=int(ledger_idx or 0),
                        marker_json=marker_str,
                    )
                )
            else:
                if int(ledger_idx or 0) > row.last_ledger_index:
                    row.last_ledger_index = int(ledger_idx)
                row.marker_json = marker_str

    async def ingest_poll_once(
        self,
        db: AsyncSession,
        org_id: UUID,
        *,
        cfg: XrplAdapterConfig | None = None,
        rpc_client: Any = None,
        alert_threshold: float | None = None,
        case_threshold: float | None = None,
    ) -> dict[str, Any]:
        """Execute one incremental XRPL JSON-RPC poll, persist, score, and raise threshold-gated alerts/cases."""
        active_cfg = cfg or self._active_config or self.build_config()
        a_thr = float(self._alert_threshold if alert_threshold is None else alert_threshold)
        c_thr = float(self._case_threshold if case_threshold is None else case_threshold)

        adapter = XrplIngestionAdapter(active_cfg)
        saved_cursors = await self.load_cursors(db, org_id, active_cfg.network, active_cfg.accounts)
        poll_res = await adapter.poll_accounts(cursors=saved_cursors, client=rpc_client)

        self._metrics["polls_completed"] += 1
        self._metrics["txs_fetched"] += poll_res.raw_fetched
        self._metrics["skipped_non_xrp"] += poll_res.skipped_non_xrp
        self._metrics["rate_limit_hits"] += poll_res.rate_limit_hits
        self._metrics["last_poll_at"] = datetime.now(timezone.utc).isoformat()

        persisted_count = 0
        events_emitted = 0
        skipped_dup = 0
        scored_cnt = 0
        abstained_cnt = 0
        alerts_cnt = 0
        cases_cnt = 0

        if not poll_res.clean_df.empty:
            persist_meta = await persist_transactions(
                db,
                org_id,
                poll_res.clean_df,
                batch_size=max(1, settings.INGESTION_BATCH_SIZE),
                max_rows=settings.MAX_INGEST_ROWS,
                emit_transaction_events=settings.XRPL_CONTINUOUS_EVENTS_ENABLED,
                event_source="xrpl",
            )
            persisted_count = int(persist_meta["inserted"])
            events_emitted = int(persist_meta.get("events_emitted", 0))
            skipped_dup = int(persist_meta["skipped_existing"] + persist_meta["skipped_duplicate_in_file"])
            await upsert_accounts(db, org_id, persist_meta["activity"], batch_size=max(1, settings.INGESTION_BATCH_SIZE))

            job = IngestionJob(
                org_id=org_id,
                filename=f"xrpl:{active_cfg.network}:{active_cfg.mode}",
                file_type="XRPL",
                file_size_bytes=0,
                status="COMPLETED",
                total_records=poll_res.raw_fetched,
                valid_records=int(len(poll_res.clean_df)),
                quality_score=poll_res.quality_report.quality_score,
            )
            db.add(job)
            await db.flush()

            accounts_set = set(poll_res.clean_df["sender_account_id"]).union(
                set(poll_res.clean_df["receiver_account_id"])
            )
            analysis_accounts, _ = select_analysis_accounts(accounts_set, settings.MAX_ANALYZED_ACCOUNTS)

            for acc_id in analysis_accounts:
                sub_df, _ = await load_account_subgraph_transactions(db, org_id, acc_id)
                scoring_df = sub_df if not sub_df.empty else poll_res.clean_df
                g2_ctx = pipeline_orchestrator.graph_v2.build_context(scoring_df)
                inv = score_xrpl_account(
                    acc_id, scoring_df, orch=pipeline_orchestrator, graph_v2_context=g2_ctx, org_id=str(org_id)
                )

                await persist_investigation(db, org_id, inv)
                await apply_investigation_risk_to_account(db, org_id, acc_id, inv)

                score = float(inv["risk_profile"]["composite_score"])
                risk_lvl = str(inv["risk_profile"]["risk_level"])
                ab_state = inv["intelligence_v2"]["abstention_state"]
                if ab_state == "ABSTAIN_HUMAN_REVIEW":
                    abstained_cnt += 1
                else:
                    scored_cnt += 1

                if score >= a_thr:
                    alerts_cnt += 1
                    xrpl_alert = Alert(
                        org_id=org_id,
                        alert_type="XRPL_INTERNATIONAL_PAYMENT_RISK",
                        severity=risk_lvl if risk_lvl in {"CRITICAL", "HIGH", "MEDIUM"} else "HIGH",
                        status="NEW",
                        title=f"XRPL {active_cfg.network.upper()} Alert: {acc_id}",
                        description=(
                            f"XRPL Temporal+Graph score {score}/100 (threshold >= {a_thr}). "
                            f"Reasons: {', '.join(inv['intelligence_v2'].get('reason_codes', []) or ['SCORE_THRESHOLD'])}"
                        ),
                        entity_type="ACCOUNT",
                        entity_id=acc_id,
                        risk_score=score,
                        risk_level=risk_lvl,
                    )
                    db.add(xrpl_alert)
                    await emit_alert_raised(
                        db,
                        xrpl_alert,
                        source="xrpl_ingestor",
                        actor_id="system:xrpl",
                    )
                if score >= c_thr:
                    cases_cnt += 1
                    xrpl_case = Case(
                        org_id=org_id,
                        case_number=f"XRPL-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{acc_id[-4:]}-{uuid.uuid4().hex[:6].upper()}",
                        title=f"XRPL High-Risk International Trail: {acc_id}",
                        description=f"Composite score {score}/100 exceeded case threshold ({c_thr}).",
                        status="OPEN",
                        priority="HIGH",
                    )
                    db.add(xrpl_case)
                    await emit_case_opened(
                        db,
                        xrpl_case,
                        actor_id="system:xrpl",
                        account_ids=[acc_id],
                        reason="XRPL composite score above case threshold",
                    )

        await self.save_cursors(db, org_id, active_cfg.network, poll_res.updated_cursors)
        await db.commit()

        self._metrics["txs_persisted"] += persisted_count
        self._metrics["txs_skipped_duplicate"] += skipped_dup
        self._metrics["events_emitted"] += events_emitted
        self._metrics["accounts_scored"] += scored_cnt
        self._metrics["accounts_abstained"] += abstained_cnt
        self._metrics["alerts_created"] += alerts_cnt
        self._metrics["cases_created"] += cases_cnt

        return {
            "raw_fetched": poll_res.raw_fetched,
            "persisted": persisted_count,
            "events_emitted": events_emitted,
            "skipped_duplicate": skipped_dup,
            "skipped_non_xrp": poll_res.skipped_non_xrp,
            "accounts_scored": scored_cnt,
            "accounts_abstained": abstained_cnt,
            "alerts_created": alerts_cnt,
            "cases_created": cases_cnt,
        }

    async def _run_loop(self) -> None:
        if self._org_id is None or self._active_config is None or self._stop_event is None:
            raise RuntimeError("XRPL subscription service is not configured")

        if self._active_config.mode == "subscribe":
            adapter = XrplIngestionAdapter(self._active_config)

            def _on_reconn(exc: Exception, attempt: int) -> None:
                self._metrics["reconnect_count"] += 1
                self._metrics["last_error"] = f"{type(exc).__name__}: {exc}"
                logger.warning("XRPL WebSocket reconnecting (attempt=%s): %s", attempt + 1, exc)

            async for rec in adapter.stream_payments(stop_event=self._stop_event, on_reconnect=_on_reconn):
                try:
                    clean_df, report = adapter.pipeline.process([rec])
                    if not clean_df.empty:
                        async with db_mod.AsyncSessionLocal() as db:
                            meta = await persist_transactions(
                                db,
                                self._org_id,
                                clean_df,
                                emit_transaction_events=settings.XRPL_CONTINUOUS_EVENTS_ENABLED,
                                event_source="xrpl",
                            )
                            await upsert_accounts(db, self._org_id, meta["activity"])
                            self._metrics["txs_fetched"] += 1
                            self._metrics["txs_persisted"] += int(meta["inserted"])
                            self._metrics["events_emitted"] += int(
                                meta.get("events_emitted", 0)
                            )
                            await db.commit()
                except Exception as exc:
                    self._metrics["last_error"] = f"{type(exc).__name__}: {exc}"
            return

        # Default: JSON-RPC polling loop
        while not self._stop_event.is_set():
            try:
                async with db_mod.AsyncSessionLocal() as db:
                    await self.ingest_poll_once(db, self._org_id, cfg=self._active_config)
                self._metrics["last_error"] = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._metrics["last_error"] = f"{type(exc).__name__}: {exc}"
                logger.warning("XRPL poll iteration failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=max(1.0, self._poll_interval_seconds))
            except asyncio.TimeoutError:
                continue

    async def start(
        self,
        org_id: UUID,
        *,
        overrides: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if self._task is not None and not self._task.done():
                # Single process-wide connector: never leak or share another tenant's config.
                if self._org_id is not None and self._org_id != org_id:
                    raise HTTPException(
                        status_code=409,
                        detail="XRPL connector is already running for another organization.",
                    )
                return await self.get_status(org_id=org_id)

            ov = dict(overrides or {})
            cfg = self.build_config(ov)
            if "poll_interval_seconds" in ov and ov["poll_interval_seconds"] is not None:
                self._poll_interval_seconds = max(1.0, float(ov["poll_interval_seconds"]))
            if "alert_risk_threshold" in ov and ov["alert_risk_threshold"] is not None:
                self._alert_threshold = float(ov["alert_risk_threshold"])
            if "case_risk_threshold" in ov and ov["case_risk_threshold"] is not None:
                self._case_threshold = float(ov["case_risk_threshold"])

            self._org_id = org_id
            self._active_config = cfg
            self._stop_event = asyncio.Event()
            self._metrics["last_error"] = None
            self._task = asyncio.create_task(self._run_loop(), name=f"xrpl-ingestor-{cfg.network}")
            return await self.get_status(org_id=org_id)

    async def stop(self, *, org_id: UUID | None = None) -> dict[str, Any]:
        async with self._lock:
            running = self._task is not None and not self._task.done()
            if (
                running
                and org_id is not None
                and self._org_id is not None
                and self._org_id != org_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="XRPL connector is owned by another organization.",
                )
            if self._stop_event is not None:
                self._stop_event.set()
            if self._task is not None:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
                self._task = None
            self._org_id = None
            self._active_config = None
            self._stop_event = None
            return await self.get_status(org_id=org_id)

    async def get_status(
        self,
        db: AsyncSession | None = None,
        org_id: UUID | None = None,
    ) -> dict[str, Any]:
        running = self._task is not None and not self._task.done()
        # Never expose the owning tenant's accounts, RPC URL or cursors to another org.
        if (
            running
            and org_id is not None
            and self._org_id is not None
            and self._org_id != org_id
        ):
            return {"running": True, "owner": "another_organization"}
        cfg = self._active_config or self.build_config()
        cursors_out: dict[str, dict[str, Any]] = {}
        eff_org = org_id or self._org_id
        if db is not None and eff_org is not None and cfg.accounts:
            loaded = await self.load_cursors(db, eff_org, cfg.network, cfg.accounts)
            cursors_out = {
                acc: {"last_ledger_index": idx, "has_marker": m is not None}
                for acc, (idx, m) in loaded.items()
            }
        return {
            "running": running,
            "network": cfg.network,
            "mode": cfg.mode,
            "rpc_url": cfg.resolved_rpc_url(),
            "ws_url": cfg.resolved_ws_url(),
            "accounts": list(cfg.accounts),
            "currency_mode": cfg.currency_mode,
            "reference_currency": cfg.reference_currency,
            "poll_interval_seconds": self._poll_interval_seconds,
            "alert_risk_threshold": self._alert_threshold,
            "case_risk_threshold": self._case_threshold,
            "cursors": cursors_out,
            **self._metrics,
        }


xrpl_ingestor = XrplIngestionService()
