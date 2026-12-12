"""Thin HTTP client for communicating with the standalone AEGIS ML service (src/api)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
from app.core.config import settings

logger = logging.getLogger("aegis.ml_client")


class MLServiceUnavailableError(Exception):
    """Raised when the ML inference service cannot be reached or times out."""


class MLServiceValidationError(Exception):
    """Raised when the ML inference service rejects the request payload or dataset."""

    def __init__(self, detail: Any = "Invalid ML scoring request.", status_code: int = 422) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(str(detail))


class MLServiceClient:
    """Async HTTP client wrapping the standalone FastAPI ML service."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int = 2,
    ) -> None:
        self.base_url = (base_url or settings.ML_SERVICE_URL).rstrip("/")
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.ML_SERVICE_TIMEOUT_SECONDS
        )
        self.max_retries = max_retries
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None

    def _get_client(self) -> httpx.AsyncClient:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if (
            self._client is None
            or self._client.is_closed
            or (loop is not None and self._client_loop is not loop)
        ):
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            )
            self._client_loop = loop
        return self._client

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        retries: int | None = None,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        max_retries = self.max_retries if retries is None else max(0, retries)
        attempts = max_retries + 1
        for attempt in range(attempts):
            try:
                client = self._get_client()
                response = await client.request(
                    method,
                    path,
                    json=json,
                    params=params,
                    files=files,
                    data=data,
                    timeout=timeout if timeout is not None else self.timeout_seconds,
                )
                if response.status_code in {400, 404, 413, 422}:
                    detail: Any = "Invalid ML scoring request."
                    try:
                        body = response.json()
                        if isinstance(body, dict) and body.get("detail"):
                            detail = body["detail"]
                    except ValueError:
                        logger.debug("ML service validation response was not JSON.")
                    raise MLServiceValidationError(detail, status_code=response.status_code)
                if response.status_code >= 500:
                    raise MLServiceUnavailableError(
                        f"ML service returned HTTP {response.status_code}"
                    )
                response.raise_for_status()
                return dict(response.json())
            except MLServiceValidationError:
                raise
            except (httpx.TimeoutException, httpx.TransportError, MLServiceUnavailableError) as exc:
                last_exc = exc
                logger.warning(
                    "ML service request failed (method=%s path=%s attempt=%d/%d): %s",
                    method,
                    path,
                    attempt + 1,
                    attempts,
                    type(exc).__name__,
                )
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.1 * (2**attempt))
            except httpx.HTTPError as exc:
                raise MLServiceUnavailableError(f"ML service HTTP error: {type(exc).__name__}") from exc

        raise MLServiceUnavailableError(
            f"ML service unreachable at {self.base_url}"
        ) from last_exc

    async def health_check(self) -> dict[str, Any]:
        """Check ML service health and loaded dataset models (fail fast when offline)."""
        return await self._request(
            "GET",
            "/health",
            timeout=min(2.0, self.timeout_seconds) if self.timeout_seconds else 2.0,
            retries=0,
        )

    async def score_transaction(
        self,
        record: dict[str, Any],
        dataset: str,
        mode: str = "realtime",
        top_k: int = 5,
        explain: bool = True,
        transaction_id: str | int | None = None,
        entity_key: str | None = None,
    ) -> dict[str, Any]:
        """Score a transaction or event against the specified dataset model."""
        is_replay = mode == "replay" or transaction_id is not None or entity_key is not None
        if not is_replay and (not isinstance(record, dict) or not record):
            raise MLServiceValidationError("record must be a non-empty JSON object.")
        logger.info(
            "Dispatching ML score request dataset=%s mode=%s feature_count=%d explain=%s",
            dataset,
            mode,
            len(record or {}),
            explain,
        )
        return await self._request(
            "POST",
            "/score",
            json={
                "record": record or {},
                "dataset": dataset,
                "mode": mode,
                "transaction_id": transaction_id,
                "entity_key": entity_key,
                "top_k": top_k,
                "explain": explain,
            },
            retries=1,
        )

    async def score_account_onboarding(
        self,
        record: dict[str, Any],
        top_k: int = 5,
        explain: bool = True,
        mode: str = "realtime",
        transaction_id: str | int | None = None,
        entity_key: str | None = None,
    ) -> dict[str, Any]:
        """Score an account onboarding application using the BAF model."""
        return await self.score_transaction(
            record=record,
            dataset="baf",
            mode=mode,
            top_k=top_k,
            explain=explain,
            transaction_id=transaction_id,
            entity_key=entity_key,
        )

    async def fetch_replay_samples(self, dataset: str, limit: int = 8) -> dict[str, Any]:
        """Fetch sample test-split transactions for replay mode."""
        return await self._request(
            "GET",
            "/replay-samples",
            params={"dataset": dataset, "limit": limit},
            retries=0,
        )

    async def fetch_schema(self, dataset: str) -> dict[str, Any]:
        """Fetch expected CSV schema and sample row for a dataset."""
        return await self._request("GET", "/schema", params={"dataset": dataset}, retries=0)

    async def score_batch(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        dataset: str,
        column_mapping: str | None = None,
    ) -> dict[str, Any]:
        """Forward a CSV batch upload to the ML inference service."""
        logger.info(
            "Dispatching ML batch score dataset=%s filename=%s size_bytes=%d",
            dataset,
            filename,
            len(file_bytes),
        )
        form_data = {"column_mapping": column_mapping} if column_mapping else None
        return await self._request(
            "POST",
            "/score-batch",
            params={"dataset": dataset},
            files={"file": (filename or "batch.csv", file_bytes, "text/csv")},
            data=form_data,
            timeout=httpx.Timeout(max(self.timeout_seconds, 300.0), connect=5.0),
        )

    async def fetch_clusters(self, limit: int = 6) -> dict[str, Any]:
        """Fetch flagged mule/fraud clusters from the ML service."""
        return await self._request("GET", "/clusters", params={"limit": limit}, retries=0)


_default_client: MLServiceClient | None = None


def get_ml_client() -> MLServiceClient:
    """Dependency provider returning the shared MLServiceClient instance."""
    global _default_client
    if _default_client is None:
        _default_client = MLServiceClient()
    return _default_client
