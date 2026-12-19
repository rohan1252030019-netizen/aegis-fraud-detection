"""AEGIS - API v1 Router Aggregator"""
from fastapi import APIRouter
from app.api.v1 import (
    accounts_transactions,
    analytics_clickhouse,
    analytics_graph,
    audit,
    auth,
    cases,
    continuous_ml,
    ingestion,
    live_monitoring,
    ml_live,
    monitoring,
    service_clients,
    simulator,
    system_health,
    xrpl,
)

api_router = APIRouter()

api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(accounts_transactions.router, tags=["Accounts & Transactions"])
api_router.include_router(analytics_graph.router, tags=["Analytics & Graph"])
api_router.include_router(analytics_clickhouse.router, tags=["Analytics (ClickHouse)"])
api_router.include_router(cases.router, tags=["Case Management & Investigation"])
api_router.include_router(monitoring.router, tags=["Mule Monitoring & Evidence"])
api_router.include_router(ingestion.router, tags=["Unified Event Ingestion"])
api_router.include_router(service_clients.router, tags=["Service Client Administration"])
api_router.include_router(simulator.router, tags=["Streaming Simulator"])
api_router.include_router(live_monitoring.router, tags=["Live Monitoring"])
api_router.include_router(audit.router, tags=["Audit Trail"])
api_router.include_router(system_health.router, tags=["System Health & Model Registry"])
api_router.include_router(xrpl.router, prefix="/xrpl", tags=["XRPL Connector"])
api_router.include_router(ml_live.router, prefix="/ml", tags=["Live ML Scoring"])
api_router.include_router(continuous_ml.router, prefix="/ml", tags=["Continuous ML"])
