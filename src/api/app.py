"""FastAPI inference service: `uvicorn src.api.app:app --port 8080`."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from src.api.batch import get_dataset_schema, score_batch_csv
from src.api.predict import ROOT, FraudPredictor, find_default_artifact
from src.api.replay import ReplayFeatureStore

PREFERRED_BY_DATASET: dict[str, tuple[str, ...]] = {
    "baf": ("xgboost.joblib", "lightgbm.joblib", "logistic_regression.joblib"),
    "ieee_cis": ("lightgbm.joblib", "xgboost.joblib", "catboost.joblib", "logistic_regression.joblib"),
    "paysim": ("lightgbm.joblib", "xgboost.joblib", "logistic_regression.joblib"),
    "ibm_aml": ("lightgbm.joblib", "xgboost.joblib", "logistic_regression.joblib"),
}


class ScoreRequest(BaseModel):
    record: dict[str, Any] = Field(
        default_factory=dict,
        description="Raw transaction or account application fields (optional in replay mode).",
    )
    dataset: str | None = Field(
        default=None,
        description="Target scenario dataset: baf | ieee_cis | paysim | ibm_aml.",
    )
    mode: str = Field(default="realtime", description="Scoring mode: realtime | replay | post_hoc_audit.")
    transaction_id: str | int | None = Field(
        default=None,
        description="Test-split transaction ID for replay mode lookup.",
    )
    entity_key: str | None = Field(
        default=None,
        description="Optional entity key (card1, nameOrig, from_account) for replay lookup.",
    )
    top_k: int = Field(default=5, ge=1, le=20)
    explain: bool = Field(
        default=True,
        description="Set false to skip SHAP attribution and return score only.",
    )


class ReasonItem(BaseModel):
    feature: str
    value: float
    shap_impact: float


class ScoreResponse(BaseModel):
    dataset: str
    model_name: str
    model_version: str
    fraud_score: float
    threshold: float
    flagged: bool
    risk_band: str
    feature_completeness: float = 1.0
    warning: str | None = None
    top_reasons: list[ReasonItem]


@lru_cache(maxsize=4)
def _load_cached_clusters(cache_root_str: str, limit: int = 8) -> dict[str, Any]:
    """Build compact flagged mule/entity cluster graphs from cached parquet artifacts."""
    cache_root = Path(cache_root_str)
    clusters: list[dict[str, Any]] = []

    ibm_path = cache_root / "ibm_aml" / "ibm_aml_hi_small.parquet"
    if ibm_path.is_file():
        df = pd.read_parquet(
            ibm_path,
            columns=["from_account", "to_account", "amount_paid", "is_laundering", "pattern_type"],
        )
        laund = df[df["is_laundering"] == 1]
        for pat, grp in laund.groupby("pattern_type", observed=True):
            pat_name = str(pat)
            if pat_name in {"NORMAL", "nan"}:
                continue
            sub = grp.head(35)
            nodes_seen: dict[str, dict[str, Any]] = {}
            edges: list[dict[str, Any]] = []
            for row in sub.itertuples(index=False):
                u = str(row.from_account)
                v = str(row.to_account)
                amt = float(row.amount_paid)
                if u not in nodes_seen:
                    nodes_seen[u] = {"id": u, "kind": "account", "risk_band": "HIGH", "risk_score": 0.88}
                if v not in nodes_seen:
                    nodes_seen[v] = {"id": v, "kind": "account", "risk_band": "CRITICAL", "risk_score": 0.94}
                edges.append({"source": u, "target": v, "amount": round(amt, 2), "relation": pat_name})
            clusters.append(
                {
                    "cluster_id": f"ibm_{pat_name.lower()}",
                    "dataset": "ibm_aml",
                    "pattern_type": pat_name,
                    "risk_band": "CRITICAL" if pat_name in {"CYCLE", "STACK", "FAN-IN"} else "HIGH",
                    "total_laundering_tx": len(grp),
                    "nodes": list(nodes_seen.values())[:25],
                    "edges": edges[:35],
                }
            )
            if len(clusters) >= limit:
                break

    ieee_path = cache_root / "ieee_cis" / "ieee_cis.parquet"
    if len(clusters) < limit and ieee_path.is_file():
        df_i = pd.read_parquet(
            ieee_path,
            columns=["TransactionID", "TransactionAmt", "isFraud", "card1", "DeviceInfo", "addr1"],
        )
        fraud_i = df_i[(df_i["isFraud"] == 1) & df_i["DeviceInfo"].notna()].head(40)
        if not fraud_i.empty:
            nodes_seen_i: dict[str, dict[str, Any]] = {}
            edges_i: list[dict[str, Any]] = []
            for row in fraud_i.itertuples(index=False):
                card_id = f"CARD_{row.card1}"
                dev_id = f"DEV_{str(row.DeviceInfo)[:28]}"
                if card_id not in nodes_seen_i:
                    nodes_seen_i[card_id] = {"id": card_id, "kind": "card", "risk_band": "HIGH", "risk_score": 0.86}
                if dev_id not in nodes_seen_i:
                    nodes_seen_i[dev_id] = {"id": dev_id, "kind": "device", "risk_band": "MEDIUM", "risk_score": 0.72}
                edges_i.append(
                    {
                        "source": card_id,
                        "target": dev_id,
                        "amount": round(float(row.TransactionAmt), 2),
                        "relation": "SHARED_DEVICE",
                    }
                )
            clusters.append(
                {
                    "cluster_id": "ieee_shared_device_ring",
                    "dataset": "ieee_cis",
                    "pattern_type": "SHARED_DEVICE",
                    "risk_band": "HIGH",
                    "total_laundering_tx": len(fraud_i),
                    "nodes": list(nodes_seen_i.values())[:25],
                    "edges": edges_i[:35],
                }
            )

    return {"clusters": clusters[:limit], "source": "cached_parquet_graphs"}


def _discover_predictors(models_root: Path) -> dict[str, FraudPredictor]:
    loaded: dict[str, FraudPredictor] = {}
    for ds, candidates in PREFERRED_BY_DATASET.items():
        ds_dir = models_root / ds
        for fname in candidates:
            p = ds_dir / fname
            if p.is_file():
                loaded[ds] = FraudPredictor(p)
                break
    return loaded


def create_inference_app(
    model_path: Path | None = None,
    models_root: Path | None = None,
    cache_root: Path | None = None,
) -> FastAPI:
    state: dict[str, Any] = {
        "predictors": {},
        "default_dataset": None,
        "cache_root": cache_root or (ROOT / "cache"),
        "replay_store": ReplayFeatureStore(cache_root=cache_root or (ROOT / "cache")),
    }

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if model_path is not None:
            if model_path.is_file():
                pred = FraudPredictor(model_path)
                state["predictors"] = {pred.dataset: pred}
                state["default_dataset"] = pred.dataset
        else:
            env_path = os.environ.get("AEGIS_MODEL_PATH")
            if env_path and Path(env_path).is_file():
                pred = FraudPredictor(Path(env_path))
                state["predictors"][pred.dataset] = pred
                state["default_dataset"] = pred.dataset
            resolved_root = models_root or (ROOT / "models")
            discovered = _discover_predictors(resolved_root)
            for ds, pred in discovered.items():
                state["predictors"].setdefault(ds, pred)
            if state["default_dataset"] is None and state["predictors"]:
                fallback = find_default_artifact(resolved_root)
                if fallback is not None:
                    for ds, pred in state["predictors"].items():
                        if pred.artifact_path == fallback:
                            state["default_dataset"] = ds
                            break
                if state["default_dataset"] is None:
                    state["default_dataset"] = next(iter(state["predictors"]))
        for pred in state["predictors"].values():
            try:
                pred.score({"_warmup": 1}, top_k=1, explain=False)
            except (RuntimeError, ValueError, KeyError, TypeError):
                continue
        yield

    app = FastAPI(
        title="AEGIS Fraud & Mule Inference API",
        version="2.1.0",
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        predictors: dict[str, FraudPredictor] = state["predictors"]
        default_ds = state["default_dataset"]
        default_pred = predictors.get(default_ds) if default_ds else None
        return {
            "status": "ok" if predictors else "no_model_loaded",
            "loaded_datasets": sorted(predictors.keys()),
            "dataset": default_pred.dataset if default_pred else None,
            "model_name": default_pred.model_name if default_pred else None,
            "artifact_path": str(default_pred.artifact_path) if default_pred else None,
        }

    @app.post("/score", response_model=ScoreResponse)
    async def score(req: ScoreRequest) -> dict[str, Any]:
        predictors: dict[str, FraudPredictor] = state["predictors"]
        if not predictors:
            raise HTTPException(status_code=503, detail="No trained model artifact loaded.")
        target_ds = req.dataset or state["default_dataset"]
        if target_ds not in predictors:
            raise HTTPException(
                status_code=400,
                detail=f"Dataset '{target_ds}' is not loaded. Available: {sorted(predictors.keys())}",
            )
        pred = predictors[target_ds]
        is_replay = req.mode == "replay" or req.transaction_id is not None or req.entity_key is not None
        if is_replay:
            replay_store: ReplayFeatureStore = state["replay_store"]
            row = replay_store.lookup_row(
                target_ds,
                transaction_id=req.transaction_id,
                entity_key=req.entity_key,
            )
            if row is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Replay transaction not found for dataset '{target_ds}'.",
                )
            result = pred.score(row, top_k=req.top_k, explain=req.explain, precomputed=True)
        else:
            if not req.record:
                raise HTTPException(
                    status_code=422,
                    detail="record must be non-empty in realtime mode.",
                )
            result = pred.score(req.record, top_k=req.top_k, explain=req.explain, precomputed=False)
        result["model_version"] = f"{pred.dataset}/{pred.model_name}:v2.1.0"
        return result

    @app.get("/replay-samples")
    async def replay_samples(
        dataset: str = Query(..., description="Dataset: baf | ieee_cis | paysim | ibm_aml"),
        limit: int = Query(default=8, ge=1, le=50),
    ) -> dict[str, Any]:
        replay_store: ReplayFeatureStore = state["replay_store"]
        try:
            samples = replay_store.list_samples(dataset, limit=limit)
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"dataset": dataset, "samples": samples}

    @app.get("/schema")
    async def batch_schema(
        dataset: str = Query(..., description="Dataset: baf | ieee_cis | paysim | ibm_aml"),
    ) -> dict[str, Any]:
        return get_dataset_schema(dataset)

    @app.post("/score-batch")
    async def score_batch(
        file: Annotated[UploadFile, File()],
        dataset: str = Query(..., description="Dataset: baf | ieee_cis | paysim | ibm_aml"),
        column_mapping: str | None = Form(default=None),
        column_mapping_q: str | None = Query(default=None, alias="column_mapping"),
        response_format: str = Query(default="json", alias="format"),
    ) -> Any:
        predictors: dict[str, FraudPredictor] = state["predictors"]
        if dataset not in predictors:
            raise HTTPException(
                status_code=400,
                detail=f"Dataset '{dataset}' is not loaded. Available: {sorted(predictors.keys())}",
            )
        mapping_raw = column_mapping or column_mapping_q
        result = await score_batch_csv(
            upload=file,
            dataset=dataset,
            predictor=predictors[dataset],
            cache_root=state["cache_root"],
            column_mapping_raw=mapping_raw,
        )
        if response_format == "csv":
            return Response(
                content=result["scored_csv"],
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="{dataset}_scored.csv"'},
            )
        return result

    @app.get("/clusters")
    async def clusters(limit: int = Query(default=6, ge=1, le=20)) -> dict[str, Any]:
        return _load_cached_clusters(str(state["cache_root"]), limit=limit)

    return app


app = create_inference_app()
