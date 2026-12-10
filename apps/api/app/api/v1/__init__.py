"""AEGIS - API v1 Router Aggregator"""
from fastapi import APIRouter
from app.api.v1 import (
    auth,
    accounts_transactions,
    analytics_graph,
    audit,
    cases,
    ml_live,
    system_health,
    xrpl,
)

api_router = APIRouter()

api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(accounts_transactions.router, tags=["Accounts & Transactions"])
api_router.include_router(analytics_graph.router, tags=["Analytics & Graph"])
api_router.include_router(cases.router, tags=["Case Management & Investigation"])
api_router.include_router(audit.router, tags=["Audit Trail"])
api_router.include_router(system_health.router, tags=["System Health & Model Registry"])
api_router.include_router(xrpl.router, prefix="/xrpl", tags=["XRPL Connector"])
api_router.include_router(ml_live.router, prefix="/ml", tags=["Live ML Scoring"])
