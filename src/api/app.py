"""FastAPI inference service: `uvicorn src.api.app:app --port 8080`."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from src.api.predict import FraudPredictor, find_default_artifact


class ScoreRequest(BaseModel):
    record: dict[str, Any] = Field(..., description="Raw transaction or account application fields.")
    top_k: int = Field(default=5, ge=1, le=20)


class ReasonItem(BaseModel):
    feature: str
    value: float
    shap_impact: float


class ScoreResponse(BaseModel):
    dataset: str
    model_name: str
    fraud_score: float
    threshold: float
    flagged: bool
    risk_band: str
    top_reasons: list[ReasonItem]


def create_inference_app(model_path: Path | None = None) -> FastAPI:
    state: dict[str, FraudPredictor | None] = {"predictor": None}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        resolved = model_path
        if resolved is None:
            env_path = os.environ.get("AEGIS_MODEL_PATH")
            resolved = Path(env_path) if env_path else find_default_artifact()
        if resolved is not None and resolved.is_file():
            state["predictor"] = FraudPredictor(resolved)
        yield

    app = FastAPI(
        title="AEGIS Fraud & Mule Inference API",
        version="2.1.0",
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        pred = state["predictor"]
        return {
            "status": "ok" if pred is not None else "no_model_loaded",
            "dataset": pred.dataset if pred else None,
            "model_name": pred.model_name if pred else None,
            "artifact_path": str(pred.artifact_path) if pred else None,
        }

    @app.post("/score", response_model=ScoreResponse)
    async def score(req: ScoreRequest) -> dict[str, Any]:
        pred = state["predictor"]
        if pred is None:
            raise HTTPException(status_code=503, detail="No trained model artifact loaded.")
        return pred.score(req.record, top_k=req.top_k)

    return app


app = create_inference_app()
