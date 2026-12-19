"""
AEGIS - Application Configuration Module
"""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from typing import Any
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "aegis_super_secret_jwt_key_development_32chars_min_length_ok"  # noqa: S105 - explicit insecure development placeholder rejected in production
_CFG_FILE = Path(__file__).resolve()
REPO_ROOT = _CFG_FILE.parents[4] if (_CFG_FILE.parents[2].name == "api" and len(_CFG_FILE.parents) > 4) else _CFG_FILE.parents[2]


class Settings(BaseSettings):
    # Load the repository .env first, then an optional process-local .env.
    # This keeps the API working whether it is launched from the repo root or
    # from apps/api.
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    APP_NAME: str = "AEGIS"
    APP_VERSION: str = "2.0.0"
    API_V1_PREFIX: str = "/api/v1"

    # Local development defaults to SQLite. Production must set an explicit
    # PostgreSQL URL (postgresql+asyncpg://...). The URL is normalised in
    # app.db.database so both postgres:// and postgresql:// forms work.
    DATABASE_URL: str = "sqlite+aiosqlite:///./aegis.db"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE_SECONDS: int = 1800
    DB_POOL_TIMEOUT_SECONDS: int = 60
    DB_CONNECT_TIMEOUT_SECONDS: int = 30
    DB_COMMAND_TIMEOUT_SECONDS: int = 120
    DB_ECHO: bool = False

    # Ingestion / analysis limits. 0 means "no explicit limit" (the 250 MB
    # upload ceiling still applies). Limits are always reported in the API
    # response so data is never silently truncated.
    INGESTION_BATCH_SIZE: int = 1000
    MAX_INGEST_ROWS: int = 0
    ANALYSIS_BATCH_SIZE: int = 100
    MAX_ANALYZED_ACCOUNTS: int = 0
    # Bulk uploads above this size run as a durable background job instead of a
    # single request. The effective analysis cap is the smallest non-zero value
    # of MAX_ANALYZED_ACCOUNTS and INGESTION_ANALYSIS_MAX_ACCOUNTS (0 means the
    # other limit, or "all accounts" when both are 0).
    INGEST_ASYNC_THRESHOLD_BYTES: int = 2_000_000
    INGESTION_CSV_CHUNK_ROWS: int = 10_000
    INGESTION_DETECTION_CONTEXT_ROWS: int = 10_000
    INGESTION_ANALYSIS_MAX_ACCOUNTS: int = 10
    INGESTION_JOB_DIR: str = "ingestion_jobs"
    INGESTION_MAX_ACTIVE_JOBS: int = 8
    INGESTION_MAX_ACTIVE_JOBS_PER_ORG: int = 3
    # /upload/validate only needs the header plus enough rows to inspect. The web
    # client uploads at most this many bytes and declares the real size in the
    # X-AEGIS-File-Size header, so validating a 250 MB file does not require a
    # 250 MB round trip.
    UPLOAD_VALIDATE_SAMPLE_BYTES: int = 1_048_576
    INVESTIGATION_MAX_TX_ROWS: int = 25000
    WHATIF_MAX_TX_ROWS: int = 15000

    # Login & token refresh brute-force protection (Redis-backed when configured,
    # with thread-safe in-process fallback).
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 30
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    REFRESH_RATE_LIMIT_ATTEMPTS: int = 120
    REFRESH_RATE_LIMIT_WINDOW_SECONDS: int = 60

    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: str = ""
    REDIS_DB: int = 0
    REDIS_CELERY_DB: int = 1

    # Distributed investigation execution ("auto" | "celery" | "local").
    # PostgreSQL / SQL DB remains authoritative state store.
    EXECUTION_BACKEND: str = "auto"
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""
    INVESTIGATION_LEASE_SECONDS: int = 120
    INVESTIGATION_HEARTBEAT_SECONDS: int = 15
    INVESTIGATION_SOFT_TIMEOUT_SECONDS: int = 300
    INVESTIGATION_HARD_TIMEOUT_SECONDS: int = 420
    INVESTIGATION_MAX_RETRIES: int = 3
    INVESTIGATION_RETRY_BASE_SECONDS: float = 2.0

    # Audit trail cryptographic signing & anchoring (keys NEVER stored in DB or repo).
    AUDIT_SIGNING_PRIVATE_KEY_PEM: str = ""
    AUDIT_SIGNING_KEY_PATH: str = ""
    AUDIT_SIGNING_KEY_ID: str = ""
    AUDIT_PUBLIC_KEYS_JSON: str = ""
    AUDIT_PUBLIC_KEYS_PATH: str = ""
    AUDIT_REVOKED_KEYS: str = ""
    AUDIT_ANCHOR_BACKEND: str = "local_file"
    AUDIT_ANCHOR_PATH: str = "audit_anchors"
    AUDIT_ANCHOR_S3_BUCKET: str = ""
    AUDIT_ANCHOR_INTERVAL: int = 25
    AUDIT_RETENTION_DAYS: int = 2555

    # Observability & request safety
    LOG_FORMAT: str = "json"
    MAX_REQUEST_BODY_BYTES: int = 270_000_000

    # External ML Inference Service (src/api on port 8080)
    ML_SERVICE_URL: str = "http://127.0.0.1:8080"
    ML_SERVICE_TIMEOUT_SECONDS: float = 10.0
    ML_SCORE_RATE_LIMIT_PER_MINUTE: int = 300
    ML_AUTO_CASE_RISK_BAND: str | None = None  # e.g. "CRITICAL" to auto-create cases; None = off

    SECRET_KEY: str = DEFAULT_SECRET_KEY
    ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "aegis"
    JWT_AUDIENCE: str = "aegis-api"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    ALLOWED_ORIGINS: list[str] | str = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # Optional regex for additional allowed origins. Empty means no wildcard.
    ALLOWED_ORIGIN_REGEX: str = ""
    MAX_UPLOAD_SIZE_MB: int = 250
    UPLOAD_DIR: str = "uploads"

    LLM_PROVIDER: str = "none"
    LLM_MODEL: str = "llama3"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_GENERATION_TIMEOUT_SECONDS: float = 45.0
    LLM_ALLOWED_HOSTS: list[str] | str = ["localhost", "127.0.0.1", "::1"]
    LLM_ALLOW_PRIVATE_NETWORKS: bool = False
    LLM_MAX_RESPONSE_BYTES: int = 65536

    # P0 Detection Feature & Rule Configuration (v2.1.0)
    # None means "inherit config/detection_thresholds.yaml"; an explicit environment
    # value overrides YAML (env > YAML > code fallback).
    BALANCE_IS_PRE_TX: bool | None = None
    ACCOUNT_BALANCE_SEMANTICS: str | None = None  # "PRE_TX" | "POST_TX"
    GEO_MAX_SPEED_KMH: float | None = None
    SHARED_IP_WINDOW_SECONDS: float | None = None
    SHARED_IP_MIN_ACCOUNTS: int | None = None
    SHARED_IP_ALLOWLIST: list[str] | str | None = None
    SHARED_IP_SKIP_PRIVATE_AND_CGNAT: bool | None = None
    COLD_START_MIN_TX: int | None = None

    # XRP Ledger (XRPL) International Payment Connector
    XRPL_NETWORK: str = "testnet"  # "testnet" (default) | "mainnet"
    XRPL_MODE: str = "poll"  # "poll" | "subscribe"
    XRPL_RPC_URL: str = ""
    XRPL_WS_URL: str = ""
    XRPL_WATCH_ACCOUNTS: list[str] | str = []
    XRPL_POLL_INTERVAL_SECONDS: float = 15.0
    XRPL_CURRENCY_MODE: str = "xrp_only"  # "xrp_only" | "convert"
    XRPL_REFERENCE_CURRENCY: str = "XRP"
    XRPL_CONVERSION_RATES_JSON: str = "{}"
    XRPL_ACCOUNT_COUNTRY_MAP_JSON: str = "{}"
    XRPL_ALERT_RISK_THRESHOLD: float = 60.0
    XRPL_CASE_RISK_THRESHOLD: float = 80.0
    # Phase 5/8: emit validated transaction.ingested events from XRPL into the
    # outbox (requires EVENT_OUTBOX_ENABLED and EVENT_OUTBOX_TRANSACTION_ENABLED)
    # so continuous ML/monitoring consumers see XRPL flows. Existing XRPL
    # scoring/cursor behavior is unchanged.
    XRPL_CONTINUOUS_EVENTS_ENABLED: bool = False
    XRPL_RECONNECT_BASE_SECONDS: float = 1.0
    XRPL_RECONNECT_MAX_SECONDS: float = 60.0

    # Event plane (v3). Off by default: the v2 batch/replay path is unchanged.
    EVENT_OUTBOX_ENABLED: bool = False
    EVENT_OUTBOX_CONSUMER_ENABLED: bool = False
    EVENT_OUTBOX_BATCH_SIZE: int = 100
    EVENT_OUTBOX_LEASE_SECONDS: int = 300
    # Per-producer switches. Each is inert unless EVENT_OUTBOX_ENABLED is on.
    EVENT_OUTBOX_INGESTION_ENABLED: bool = False
    EVENT_OUTBOX_SCORING_ENABLED: bool = False
    EVENT_OUTBOX_ALERT_ENABLED: bool = False
    EVENT_OUTBOX_CASE_ENABLED: bool = False
    EVENT_OUTBOX_INVESTIGATION_ENABLED: bool = False
    # Upper bound on batch events per ingestion job; the completion event is
    # extra. 100 keeps a 1.36M-row file at 101 events instead of 1.36M.
    EVENT_OUTBOX_MAX_EVENTS_PER_JOB: int = 100
    # Consumer delivery policy. Delivery is at-least-once; the projection apply is
    # idempotent per event id, so redelivery is safe but exactly-once is not claimed.
    EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS: int = 8
    EVENT_OUTBOX_RETRY_BASE_SECONDS: float = 5.0
    EVENT_OUTBOX_RETRY_MAX_SECONDS: float = 300.0
    # Celery outbox worker: beat polls every N seconds and drains a bounded batch.
    EVENT_OUTBOX_WORKER_ENABLED: bool = False
    EVENT_OUTBOX_POLL_INTERVAL_SECONDS: float = 10.0
    EVENT_OUTBOX_WORKER_BATCH_SIZE: int = 100
    EVENT_OUTBOX_WORKER_ORG_ID: str = ""

    # TimescaleDB shadow time-series store (Phase 2). Off by default and inert
    # unless the optional TimescaleDB Compose override/migration 0010 is present.
    TIMESCALE_ENABLED: bool = False
    TIMESCALE_READS_ENABLED: bool = False
    TIMESCALE_BACKFILL_CHUNK_SIZE: int = 5000

    # Redis online feature store (Phase 3). Off by default; requires Redis and
    # an outbox consumer applying transaction.ingested events. Reads are never
    # treated as fresh past REDIS_FEATURE_STALE_SECONDS.
    EVENT_OUTBOX_TRANSACTION_ENABLED: bool = False
    REDIS_FEATURES_ENABLED: bool = False
    REDIS_FEATURES_READS_ENABLED: bool = False
    REDIS_FEATURE_TTL_SECONDS: int = 604800
    REDIS_FEATURE_STALE_SECONDS: int = 300
    REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS: int = 604800
    REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS: float = 1.0
    REDIS_FEATURE_SCAN_LIMIT: int = 1000
    REDIS_FEATURE_KEY_PREFIX: str = "aegis:feat"

    # Neo4j durable graph projection (Phase 4). Off by default; the in-process
    # graph detector remains the default read path and the fallback whenever
    # Neo4j is disabled, absent or unreachable. No password default is provided.
    NEO4J_URI: str = "bolt://127.0.0.1:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = ""
    NEO4J_DATABASE: str = "neo4j"
    NEO4J_PROJECTION_ENABLED: bool = False
    NEO4J_GRAPH_READS_ENABLED: bool = False
    NEO4J_CONNECTION_TIMEOUT_SECONDS: float = 2.0
    NEO4J_QUERY_TIMEOUT_SECONDS: float = 5.0
    NEO4J_PROJECTION_LAG_WARN_SECONDS: float = 300.0

    # Phase 6 stateful mule monitoring and investigation evidence. Off by
    # default; monitoring state is an analyst-review indicator only (never
    # freezes accounts or moves money) and links to existing Case rows.
    MULE_MONITORING_ENABLED: bool = False
    MULE_MONITORING_POLICY_ENABLED: bool = False
    EVENT_OUTBOX_MONITORING_ENABLED: bool = False
    MULE_MONITORING_LEASE_SECONDS: int = 30
    MULE_MONITORING_RISK_SUSPICIOUS: float = 60.0
    MULE_MONITORING_RISK_HIGH: float = 80.0
    MULE_MONITORING_WINDOW_DAYS: int = 30

    # Continuous streaming simulator (Phase 7). Off by default. Replays
    # synthetic/fixture records through the unified ingestion service; never
    # presented as live customer data. Each tick advances a durable checkpoint.
    SIMULATOR_ENABLED: bool = False
    SIMULATOR_MAX_BATCH_PER_TICK: int = 100
    SIMULATOR_DEFAULT_TPS: float = 5.0
    SIMULATOR_MAX_TOTAL_EVENTS: int = 100_000
    SIMULATOR_TICK_INTERVAL_SECONDS: float = 5.0

    # Continuous ML fast/deep path (Phase 5/6 upgrade). Consumes validated
    # transaction.ingested events from the outbox; off by default. Alert and
    # deep investigation triggers are analyst-review signals, never decisions.
    CONTINUOUS_ML_ENABLED: bool = False
    CONTINUOUS_ML_DATASET: str = "paysim"
    CONTINUOUS_ML_ALERT_ENABLED: bool = False
    CONTINUOUS_ML_ALERT_THRESHOLD: float = 60.0
    CONTINUOUS_ML_DEEP_ENABLED: bool = False
    CONTINUOUS_ML_DEEP_THRESHOLD: float = 80.0

    # Live monitoring API/UI (Phase 7). Reads are tenant-scoped and report
    # DISABLED/DEGRADED/UNAVAILABLE explicitly instead of synthesizing data.
    LIVE_MONITORING_ENABLED: bool = False
    LIVE_MONITORING_POLL_SECONDS: float = 2.0
    LIVE_MONITORING_SSE_SECONDS: float = 15.0
    LIVE_MONITORING_MAX_EVENTS: int = 50

    # Optional Kafka sink (Phase 7/streaming profile). Off by default; requires
    # the optional aiokafka package and a running broker. The outbox remains
    # the authoritative transport when Kafka is disabled or unavailable.
    KAFKA_ENABLED: bool = False
    KAFKA_BOOTSTRAP_SERVERS: str = "127.0.0.1:9092"
    KAFKA_TOPIC_EVENTS: str = "aegis.events.v1"
    KAFKA_CLIENT_ID: str = "aegis-api"
    KAFKA_PUBLISH_TIMEOUT_SECONDS: float = 5.0
    # Optional application-level Kafka consumer group (final hardening). Off by
    # default; the outbox/Celery consumer remains the lightweight default path.
    KAFKA_CONSUMER_ENABLED: bool = False
    KAFKA_CONSUMER_GROUP_ID: str = "aegis-event-consumers"
    KAFKA_CONSUMER_TOPIC: str = ""  # empty -> KAFKA_TOPIC_EVENTS
    KAFKA_CONSUMER_DEAD_LETTER_SUFFIX: str = ".dlq"
    KAFKA_CONSUMER_MAX_ATTEMPTS: int = 3
    KAFKA_CONSUMER_RETRY_BACKOFF_SECONDS: float = 0.2
    KAFKA_CONSUMER_POLL_TIMEOUT_MS: int = 1000
    KAFKA_CONSUMER_MAX_MESSAGES: int = 100
    KAFKA_CONSUMER_AUTO_OFFSET_RESET: str = "earliest"
    KAFKA_CONSUMER_ORG_ID: str = ""  # optional single-tenant restriction

    # Phase 8 secure service-to-service ingestion and event-plane auth. Off by
    # default; service clients authenticate with a per-client id + hashed
    # secret (never logged, never stored in plaintext). Events are validated
    # against the registry and rejected records land in event_dead_letter.
    UNIFIED_INGESTION_ENABLED: bool = False
    UNIFIED_INGESTION_MAX_BATCH: int = 1000
    SERVICE_INGEST_RATE_LIMIT_PER_MINUTE: int = 600
    SERVICE_CLIENT_DEFAULT_TTL_DAYS: int = 90

    # ClickHouse analytics projection (Phase 5). Off by default; append-only
    # event/score tables with tenant/time ordering and event-id dedupe. Reads
    # are separately gated and return 503 with a reason when unavailable.
    CLICKHOUSE_ENABLED: bool = False
    CLICKHOUSE_READS_ENABLED: bool = False
    CLICKHOUSE_URL: str = "http://127.0.0.1:8123"
    CLICKHOUSE_DATABASE: str = "aegis_analytics"
    CLICKHOUSE_USER: str = "default"
    CLICKHOUSE_PASSWORD: str = ""
    CLICKHOUSE_TIMEOUT_SECONDS: float = 5.0

    # Live Hybrid GNN Serving (Feature-flagged default OFF)
    ENABLE_LIVE_GNN: bool = False
    GNN_TIMEOUT_MS: float = 300.0
    GNN_SUBGRAPH_LOOKBACK_DAYS: int = 30
    GNN_SUBGRAPH_HOPS: int = 2
    GNN_SUBGRAPH_MAX_NODES: int = 250
    GNN_FUSION_WEIGHT: float = 0.20

    # JA3 TLS Fingerprint Signal (Feature-flagged default OFF; trusted reverse-proxy only)
    ENABLE_JA3_SIGNAL: bool = False
    JA3_TRUSTED_PROXIES: list[str] | str = []
    JA3_PROXY_SHARED_SECRET: str = ""
    JA3_SHARED_WINDOW_SECONDS: float = 3600.0
    JA3_SHARED_MIN_ACCOUNTS: int = 3
    JA3_ROTATION_WINDOW_SECONDS: float = 3600.0
    JA3_ROTATION_MIN_DISTINCT: int = 4
    JA3_CONFIG_PATH: str = ""

    @field_validator("ALLOWED_ORIGINS", "LLM_ALLOWED_HOSTS", "SHARED_IP_ALLOWLIST", "XRPL_WATCH_ACCOUNTS", "JA3_TRUSTED_PROXIES", mode="before")
    @classmethod
    def parse_origins(cls, v: Any) -> Any:
        if v is None:
            return None
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"

    def redis_url(self, db: int | None = None) -> str:
        target_db = self.REDIS_DB if db is None else db
        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/{target_db}"

    @property
    def effective_celery_broker_url(self) -> str:
        return self.CELERY_BROKER_URL.strip() or self.redis_url(self.REDIS_CELERY_DB)

    @property
    def effective_celery_result_backend(self) -> str:
        return self.CELERY_RESULT_BACKEND.strip() or self.effective_celery_broker_url


def validate_runtime_settings(cfg: "Settings") -> None:
    """Refuse to boot a production deployment with development defaults."""
    if not cfg.is_production:
        return

    problems: list[str] = []
    if cfg.SECRET_KEY == DEFAULT_SECRET_KEY or len(cfg.SECRET_KEY) < 32:
        problems.append("SECRET_KEY must be a unique value of at least 32 characters")
    if cfg.DEBUG:
        problems.append("DEBUG must be false in production")
    if not cfg.ALLOWED_ORIGINS:
        problems.append("ALLOWED_ORIGINS must list the trusted UI origins")
    if problems:
        raise RuntimeError(
            "Unsafe production configuration: " + "; ".join(problems)
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
