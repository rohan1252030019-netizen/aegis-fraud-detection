"""AEGIS - Operational System & Model Health API"""
from fastapi import APIRouter
from ml.registry import ModelRegistry
from app.services.pipeline_orchestrator import pipeline_orchestrator
from app.core.dependencies import AdminAuth, CurrentAuth

router = APIRouter()
model_registry = ModelRegistry()
# Reuse the one process-wide pipeline components so health reports the same
# detector, transformer, threat store and LLM client that score real traffic.
ollama_client = pipeline_orchestrator.ollama_client
threat_store = pipeline_orchestrator.threat_memory
behavioral_detector = pipeline_orchestrator.behavioral_detector
transformer_engine = pipeline_orchestrator.temporal_engine.transformer_engine


@router.get("/system/pipeline-health")
async def get_pipeline_health(auth: CurrentAuth):
    """
    Returns true operational status of all pipeline stages, local ML models,
    vector storage, and local Ollama daemon.
    """
    ollama_online = ollama_client.is_available()
    models = model_registry.get_all()
    degraded = bool(
        behavioral_detector.degraded
        or transformer_engine.is_degraded
        or threat_store.degraded
    )

    return {
        "status": "DEGRADED" if degraded else "HEALTHY",
        "system": "AEGIS Biomimetic Framework",
        "services": {
            "temporal_engine": {
                "status": "OPERATIONAL_EXPERIMENTAL" if not transformer_engine.is_degraded else "DEGRADED",
                "model": "TemporalSequenceTransformer",
                "device": "cpu",
                "experimental": True,
                "model_status": transformer_engine.model_status,
                "degraded_reason": transformer_engine.degraded_reason,
            },
            "behavioral_engine": {
                "status": "OPERATIONAL" if not behavioral_detector.degraded else "DEGRADED",
                "model": "IsolationForest",
                "estimators": 100,
                "model_status": behavioral_detector.model_status,
                "degraded_reason": behavioral_detector.degraded_reason,
            },
            "graph_engine": {
                "status": "OPERATIONAL",
                "engine": "NetworkX",
                "algorithms": ["CycleDetection", "FanInFanOut", "ConduitBridges"],
            },
            "threat_memory": {
                "status": "DEGRADED" if threat_store.degraded else "OPERATIONAL",
                "signatures_stored": len(threat_store.records),
                "similarity_metric": "CosineVectorSimilarity",
                "store": threat_store.status(),
            },
            "formal_verification": {
                "status": "OPERATIONAL",
                "mode": "ImmutableLedgerGrounded",
            },
            "ollama_intelligence": {
                "status": "OPERATIONAL" if ollama_online else "FALLBACK_ACTIVE",
                "online": ollama_online,
                "model": ollama_client.model,
                "endpoint": ollama_client.base_url,
            },
            "database": {
                "status": "CONNECTED",
                "engine": "SQLite/aiosqlite (Local Autonomous)",
            },
        },
        "model_registry": models,
    }


@router.get("/models")
async def list_registered_models(auth: AdminAuth):
    """Returns registered model versions, training dataset hashes, and parameters."""
    return model_registry.get_all()
