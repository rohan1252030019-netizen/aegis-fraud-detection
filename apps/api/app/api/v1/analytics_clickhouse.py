"""AEGIS - ClickHouse Analytics API (Phase 5).

All routes are tenant-scoped, authenticated, flag-gated and fail closed with an
explicit HTTP 503 when ClickHouse is disabled or unreachable. They never return
an empty chart pretending zero activity.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.core.dependencies import CurrentAuth, require_org
from app.services.clickhouse_analytics import (
    ClickHouseUnavailable,
    account_risk_distribution,
    alert_funnel,
    alert_trends,
    daily_event_counts,
    investigation_statistics,
    projection_health,
    score_band_summary,
    transaction_throughput,
    transaction_volume,
)

router = APIRouter()


def _unavailable(exc: ClickHouseUnavailable) -> HTTPException:
    return HTTPException(status_code=503, detail=f"ClickHouse analytics unavailable: {exc}")


@router.get("/analytics/events/daily")
async def get_daily_event_counts(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await daily_event_counts(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {
        "source": "clickhouse",
        "org_id": str(org_id),
        "days": days,
        "rows": rows,
    }


@router.get("/analytics/scores/summary")
async def get_score_band_summary(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await score_band_summary(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {
        "source": "clickhouse",
        "org_id": str(org_id),
        "days": days,
        "rows": rows,
    }


@router.get("/analytics/alert-funnel")
async def get_alert_funnel(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await alert_funnel(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {
        "source": "clickhouse",
        "org_id": str(org_id),
        "days": days,
        "rows": rows,
    }


@router.get("/analytics/transactions/throughput")
async def get_transaction_throughput(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await transaction_throughput(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", "org_id": str(org_id), "days": days, "rows": rows}


@router.get("/analytics/transactions/volume")
async def get_transaction_volume(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await transaction_volume(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", "org_id": str(org_id), "days": days, "rows": rows}


@router.get("/analytics/risk-distribution")
async def get_account_risk_distribution(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await account_risk_distribution(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", "org_id": str(org_id), "days": days, "rows": rows}


@router.get("/analytics/alerts/trends")
async def get_alert_trends(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await alert_trends(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", "org_id": str(org_id), "days": days, "rows": rows}


@router.get("/analytics/investigations/summary")
async def get_investigation_statistics(
    auth: CurrentAuth,
    days: int = Query(default=30, ge=1, le=365),
):
    org_id = require_org(auth)
    try:
        rows = await investigation_statistics(org_id, days=days)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", "org_id": str(org_id), "days": days, "rows": rows}


@router.get("/analytics/projection-health")
async def get_projection_health(auth: CurrentAuth):
    org_id = require_org(auth)
    try:
        data = await projection_health(org_id)
    except ClickHouseUnavailable as exc:
        raise _unavailable(exc)
    return {"source": "clickhouse", **data}
