"""Phase 3 Redis online feature store.

Online entity state is maintained per ``(org_id, entity_id)`` in a versioned
Redis hash::

    aegis:feat:{org_id}:{entity_id}:v1

The v2 ``transactions`` table remains the source of truth. This store is a
derived, disposable projection of ``transaction.ingested`` events applied by
the outbox consumer (or by direct calls in tests). It is never the only copy.

Design invariants:

* **Versioned schema.** The key carries ``:v1`` and every hash stores
  ``schema_version=1``. A reader rejects a hash whose schema version does not
  match instead of guessing.
* **Atomic updates.** One Lua script checks the event-id idempotency marker,
  updates both entity hashes, recomputes wall-clock velocity/pass-through
  windows from per-entity sorted sets, updates device/geo state, refreshes all
  TTLs, and finally records the idempotency marker. Redis executes scripts
  atomically, so concurrent consumers / replays cannot double-count.
* **Idempotent by event id.** The marker key is
  ``aegis:feat:idem:{org_id}:{event_id}:v1``. The outbox ledger also records
  the event id in ``event_processed``; the Redis marker covers the case where
  the feature write succeeded before a DB commit failed and the event is
  redelivered.
* **Freshness is explicit.** ``updated_at`` is set from Redis ``TIME`` when the
  event is applied and ``last_event_at`` stores the transaction's event time.
  Reads report ``FRESH`` only inside ``REDIS_FEATURE_STALE_SECONDS``; otherwise
  ``STALE`` with ``usable_for_scoring=false``. Missing or unavailable state is
  reported as such, never silently treated as fresh.
* **Fail closed.** On SQLite-only dev with the flags off nothing is called. If
  the feature flag is on and Redis is unreachable, writes raise
  :class:`FeatureStoreUnavailable` (so the outbox consumer retries instead of
  losing the event) and reads return an explicit ``UNAVAILABLE`` status.
"""
from __future__ import annotations

import math
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.events.envelope import EventEnvelope

FEATURE_SCHEMA_VERSION = 1
FEATURE_WINDOW_1H_SECONDS = 3600
FEATURE_WINDOW_24H_SECONDS = 86400
DEFAULT_KEY_PREFIX = "aegis:feat"

# Keys (13):
#  1 idem
#  2 sender main hash
#  3 sender outbound zset
#  4 sender outbound amount hash
#  5 sender inbound zset
#  6 sender inbound amount hash
#  7 sender devices set
#  8 sender countries set
#  9 receiver main hash
# 10 receiver outbound zset
# 11 receiver outbound amount hash
# 12 receiver inbound zset
# 13 receiver inbound amount hash
#
# ARGV:
#  1 schema_version          9 sender_id
#  2 event_time_epoch       10 receiver_id
#  3 amount                 11 transaction_id
#  4 ttl_seconds            12 device_id
#  5 idem_ttl_seconds       13 ip_address
#  6 window_1h_seconds      14 location
#  7 window_24h_seconds     15 country
#  8 event_id               16 channel
_APPLY_TRANSACTION_LUA = r"""
local idem = KEYS[1]
if redis.call('EXISTS', idem) == 1 then
  return {0, 'duplicate'}
end

local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000.0

local schema = ARGV[1]
local ev_time = tonumber(ARGV[2])
local amount = tonumber(ARGV[3]) or 0
local ttl = tonumber(ARGV[4])
local idem_ttl = tonumber(ARGV[5])
local w1h = tonumber(ARGV[6])
local w24h = tonumber(ARGV[7])
local event_id = ARGV[8]
local sender_id = ARGV[9]
local receiver_id = ARGV[10]
local tx_id = ARGV[11]
local device_id = ARGV[12]
local ip_address = ARGV[13]
local location = ARGV[14]
local country = ARGV[15]
local channel = ARGV[16]

local amount_str = string.format('%.6f', amount)
local now_str = string.format('%.6f', now)
local ev_str = string.format('%.6f', ev_time)
local cutoff1 = now - w1h
local cutoff24 = now - w24h

local function prune(zkey, akey, cutoff)
  local expired = redis.call('ZRANGEBYSCORE', zkey, '-inf', cutoff)
  if #expired > 0 then
    redis.call('ZREMRANGEBYSCORE', zkey, '-inf', cutoff)
    for i = 1, #expired do
      redis.call('HDEL', akey, expired[i])
    end
  end
end

local function add_event(zkey, akey, member, score, val)
  local added = redis.call('ZADD', zkey, 'NX', score, member)
  if added == 1 then
    redis.call('HSET', akey, member, val)
  end
  return added
end

local function window(zkey, akey, cutoff)
  local rows = redis.call('ZRANGEBYSCORE', zkey, cutoff, '+inf', 'WITHSCORES')
  local count = 0
  local total = 0.0
  for i = 1, #rows, 2 do
    local v = tonumber(redis.call('HGET', akey, rows[i]) or '0') or 0
    count = count + 1
    total = total + v
  end
  return count, total
end

local function set_last_event(key)
  local prev = tonumber(redis.call('HGET', key, 'last_event_at') or '')
  if prev == nil or ev_time > prev then
    redis.call('HSET', key, 'last_event_at', ev_str)
  end
end

local sender_key = KEYS[2]
local sender_out = KEYS[3]
local sender_out_amt = KEYS[4]
local sender_in = KEYS[5]
local sender_in_amt = KEYS[6]
local sender_dev = KEYS[7]
local sender_ctry = KEYS[8]

prune(sender_out, sender_out_amt, cutoff24)
prune(sender_in, sender_in_amt, cutoff24)
add_event(sender_out, sender_out_amt, event_id, ev_str, amount_str)

local out1c, out1a = window(sender_out, sender_out_amt, cutoff1)
local out24c, out24a = window(sender_out, sender_out_amt, cutoff24)
local in1c, in1a = window(sender_in, sender_in_amt, cutoff1)
local in24c, in24a = window(sender_in, sender_in_amt, cutoff24)

redis.call('HINCRBY', sender_key, 'tx_count_total', 1)
redis.call('HINCRBYFLOAT', sender_key, 'tx_amount_total', amount_str)
redis.call('HINCRBY', sender_key, 'out_count_total', 1)
redis.call('HINCRBYFLOAT', sender_key, 'out_amount_total', amount_str)
redis.call('HSET', sender_key,
  'schema_version', schema,
  'entity_id', sender_id,
  'updated_at', now_str,
  'last_event_id', event_id,
  'last_transaction_id', tx_id,
  'last_counterparty_id', receiver_id,
  'outflow_count_1h', tostring(out1c),
  'outflow_amount_1h', string.format('%.6f', out1a),
  'outflow_count_24h', tostring(out24c),
  'outflow_amount_24h', string.format('%.6f', out24a),
  'velocity_count_1h', tostring(out1c),
  'velocity_amount_1h', string.format('%.6f', out1a),
  'velocity_count_24h', tostring(out24c),
  'velocity_amount_24h', string.format('%.6f', out24a),
  'inflow_count_1h', tostring(in1c),
  'inflow_amount_1h', string.format('%.6f', in1a),
  'inflow_count_24h', tostring(in24c),
  'inflow_amount_24h', string.format('%.6f', in24a),
  'passthrough_ratio_24h', string.format('%.6f', (in24a > 0 and (out24a / in24a) or 0))
)
set_last_event(sender_key)
if channel ~= '' then
  redis.call('HSET', sender_key, 'last_channel', channel)
end
if ip_address ~= '' then
  redis.call('HSET', sender_key, 'last_ip_address', ip_address)
end
if location ~= '' then
  local prev_loc = redis.call('HGET', sender_key, 'last_location')
  if prev_loc and prev_loc ~= '' and prev_loc ~= location then
    redis.call('HSET', sender_key, 'previous_location', prev_loc)
    redis.call('HINCRBY', sender_key, 'location_switch_count', 1)
  end
  redis.call('HSET', sender_key, 'last_location', location)
end
if country ~= '' then
  local prev_ctry = redis.call('HGET', sender_key, 'last_country')
  local changed = 0
  if prev_ctry and prev_ctry ~= '' and prev_ctry ~= country then
    changed = 1
    redis.call('HINCRBY', sender_key, 'country_switch_count', 1)
  end
  redis.call('SADD', sender_ctry, country)
  local ccount = redis.call('SCARD', sender_ctry)
  redis.call('HSET', sender_key,
    'last_country', country,
    'country_count', tostring(ccount),
    'geo_changed', tostring(changed)
  )
end
if device_id ~= '' then
  local added_dev = redis.call('SADD', sender_dev, device_id)
  local dcount = redis.call('SCARD', sender_dev)
  redis.call('HSET', sender_key,
    'last_device_id', device_id,
    'device_count', tostring(dcount),
    'is_new_device', tostring(added_dev)
  )
end

local receiver_key = KEYS[9]
local receiver_out = KEYS[10]
local receiver_out_amt = KEYS[11]
local receiver_in = KEYS[12]
local receiver_in_amt = KEYS[13]

prune(receiver_out, receiver_out_amt, cutoff24)
prune(receiver_in, receiver_in_amt, cutoff24)
add_event(receiver_in, receiver_in_amt, event_id, ev_str, amount_str)

local rin1c, rin1a = window(receiver_in, receiver_in_amt, cutoff1)
local rin24c, rin24a = window(receiver_in, receiver_in_amt, cutoff24)
local rout1c, rout1a = window(receiver_out, receiver_out_amt, cutoff1)
local rout24c, rout24a = window(receiver_out, receiver_out_amt, cutoff24)

redis.call('HINCRBY', receiver_key, 'tx_count_total', 1)
redis.call('HINCRBYFLOAT', receiver_key, 'tx_amount_total', amount_str)
redis.call('HINCRBY', receiver_key, 'in_count_total', 1)
redis.call('HINCRBYFLOAT', receiver_key, 'in_amount_total', amount_str)
redis.call('HSET', receiver_key,
  'schema_version', schema,
  'entity_id', receiver_id,
  'updated_at', now_str,
  'last_event_id', event_id,
  'last_transaction_id', tx_id,
  'last_counterparty_id', sender_id,
  'inflow_count_1h', tostring(rin1c),
  'inflow_amount_1h', string.format('%.6f', rin1a),
  'inflow_count_24h', tostring(rin24c),
  'inflow_amount_24h', string.format('%.6f', rin24a),
  'outflow_count_1h', tostring(rout1c),
  'outflow_amount_1h', string.format('%.6f', rout1a),
  'outflow_count_24h', tostring(rout24c),
  'outflow_amount_24h', string.format('%.6f', rout24a),
  'velocity_count_1h', tostring(rout1c),
  'velocity_amount_1h', string.format('%.6f', rout1a),
  'velocity_count_24h', tostring(rout24c),
  'velocity_amount_24h', string.format('%.6f', rout24a),
  'passthrough_ratio_24h', string.format('%.6f', (rin24a > 0 and (rout24a / rin24a) or 0))
)
set_last_event(receiver_key)

redis.call('EXPIRE', sender_key, ttl)
redis.call('EXPIRE', receiver_key, ttl)
local aux = {
  KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7], KEYS[8],
  KEYS[10], KEYS[11], KEYS[12], KEYS[13]
}
for i = 1, #aux do
  if redis.call('EXISTS', aux[i]) == 1 then
    redis.call('EXPIRE', aux[i], ttl)
  end
end
redis.call('SET', idem, '1', 'EX', idem_ttl)
return {1, 'applied'}
"""


class FeatureStoreError(RuntimeError):
    """Base error for online feature-store operations."""


class FeatureStoreUnavailable(FeatureStoreError):
    """Redis is unreachable or the feature store is disabled."""


def feature_store_enabled() -> bool:
    return bool(settings.REDIS_FEATURES_ENABLED)


def feature_reads_enabled() -> bool:
    return bool(settings.REDIS_FEATURES_ENABLED and settings.REDIS_FEATURES_READS_ENABLED)


def _key_prefix() -> str:
    return (settings.REDIS_FEATURE_KEY_PREFIX or DEFAULT_KEY_PREFIX).strip(":")


def _safe_component(value: Any) -> str:
    # Quote separators so an arbitrary account id cannot collide with another
    # tenant/entity/auxiliary key.
    return urllib.parse.quote(str(value), safe="-_.~")


def _entity_key(org_id: Any, entity_id: Any) -> str:
    return (
        f"{_key_prefix()}:{_safe_component(org_id)}:"
        f"{_safe_component(entity_id)}:v{FEATURE_SCHEMA_VERSION}"
    )


def _aux_key(org_id: Any, entity_id: Any, kind: str) -> str:
    return (
        f"{_key_prefix()}:{_safe_component(org_id)}:"
        f"{_safe_component(entity_id)}:{kind}:v{FEATURE_SCHEMA_VERSION}"
    )


def _idem_key(org_id: Any, event_id: Any) -> str:
    return (
        f"{_key_prefix()}:idem:{_safe_component(org_id)}:"
        f"{_safe_component(event_id)}:v{FEATURE_SCHEMA_VERSION}"
    )


def _entity_scan_pattern(org_id: Any | None = None) -> str:
    scope = _safe_component(org_id) if org_id is not None else "*"
    return f"{_key_prefix()}:{scope}:*:v{FEATURE_SCHEMA_VERSION}"


def _idem_scan_pattern(org_id: Any | None = None) -> str:
    scope = _safe_component(org_id) if org_id is not None else "*"
    return f"{_key_prefix()}:idem:{scope}:*"


def _new_client() -> Redis:
    return Redis.from_url(
        settings.redis_url(settings.REDIS_DB),
        socket_connect_timeout=float(settings.REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS),
        socket_timeout=float(settings.REDIS_FEATURE_SOCKET_TIMEOUT_SECONDS),
        decode_responses=True,
    )


async def _close_client(client: Redis | None) -> None:
    if client is None:
        return
    try:
        await client.aclose()
    except Exception:  # noqa: BLE001 - closing a broken pool must not mask the result
        pass


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _epoch_to_iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _parse_iso_utc(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return _as_utc(datetime.fromisoformat(text))
        except ValueError:
            pass
    return _as_utc(fallback)


def _amount_decimal(value: Any) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("amount must be numeric") from exc
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    return amount


async def apply_transaction_event(
    *,
    org_id: Any,
    event_id: Any,
    occurred_at: datetime,
    amount: Any,
    transaction_id: str,
    sender_account_id: str,
    receiver_account_id: str,
    device_id: str | None = None,
    ip_address: str | None = None,
    location: str | None = None,
    country: str | None = None,
    channel: str | None = None,
    client: Redis | None = None,
) -> dict[str, Any]:
    """Atomically apply one transaction event to both entity hashes.

    Raises :class:`FeatureStoreUnavailable` when the master flag is off or
    Redis cannot be reached; the caller (outbox consumer) must not mark the
    event applied in that case.
    """
    if not feature_store_enabled():
        raise FeatureStoreUnavailable("REDIS_FEATURES_ENABLED is off")
    org_text = str(org_id).strip()
    event_text = str(event_id).strip()
    sender = str(sender_account_id).strip()
    receiver = str(receiver_account_id).strip()
    if not org_text or not event_text or not sender or not receiver:
        raise ValueError("org_id, event_id, sender and receiver are required")

    event_time = _as_utc(occurred_at)
    amount_dec = _amount_decimal(amount)
    ttl = max(1, int(settings.REDIS_FEATURE_TTL_SECONDS))
    idem_ttl = max(1, int(settings.REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS))

    keys = [
        _idem_key(org_text, event_text),
        _entity_key(org_text, sender),
        _aux_key(org_text, sender, "outwin"),
        _aux_key(org_text, sender, "outamt"),
        _aux_key(org_text, sender, "inwin"),
        _aux_key(org_text, sender, "inamt"),
        _aux_key(org_text, sender, "devices"),
        _aux_key(org_text, sender, "countries"),
        _entity_key(org_text, receiver),
        _aux_key(org_text, receiver, "outwin"),
        _aux_key(org_text, receiver, "outamt"),
        _aux_key(org_text, receiver, "inwin"),
        _aux_key(org_text, receiver, "inamt"),
    ]
    args = [
        str(FEATURE_SCHEMA_VERSION),
        f"{event_time.timestamp():.6f}",
        format(amount_dec, "f"),
        str(ttl),
        str(idem_ttl),
        str(FEATURE_WINDOW_1H_SECONDS),
        str(FEATURE_WINDOW_24H_SECONDS),
        event_text,
        sender,
        receiver,
        str(transaction_id or ""),
        (device_id or "").strip(),
        (ip_address or "").strip(),
        (location or "").strip(),
        (country or "").strip(),
        (channel or "").strip(),
    ]

    owned = client is None
    active = _new_client() if owned else client
    try:
        result = await active.eval(_APPLY_TRANSACTION_LUA, len(keys), *keys, *args)
    except (RedisError, OSError, TimeoutError) as exc:
        raise FeatureStoreUnavailable(type(exc).__name__) from exc
    finally:
        if owned:
            await _close_client(active)

    duplicate = not (isinstance(result, (list, tuple)) and result and int(result[0]) == 1)
    return {
        "applied": not duplicate,
        "duplicate": duplicate,
        "status": "DUPLICATE" if duplicate else "APPLIED",
        "org_id": org_text,
        "event_id": event_text,
        "entity_keys": [keys[1], keys[8]],
    }


async def apply_transaction_event_from_envelope(
    envelope: EventEnvelope, *, client: Redis | None = None
) -> dict[str, Any]:
    """Apply a validated ``transaction.ingested`` envelope to Redis."""
    if envelope.event_type != "transaction.ingested":
        return {"applied": False, "skipped": True, "reason": "event_type"}
    if not feature_store_enabled():
        return {"applied": False, "skipped": True, "reason": "disabled"}
    payload = envelope.payload or {}
    required = (
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "occurred_at",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError(f"transaction.ingested payload missing {missing}")
    occurred_at = _parse_iso_utc(payload.get("occurred_at"), envelope.occurred_at)
    return await apply_transaction_event(
        org_id=envelope.org_id,
        event_id=envelope.event_id,
        occurred_at=occurred_at,
        amount=payload.get("amount"),
        transaction_id=str(payload.get("transaction_id") or ""),
        sender_account_id=str(payload.get("sender_account_id") or ""),
        receiver_account_id=str(payload.get("receiver_account_id") or ""),
        device_id=payload.get("device_id"),
        ip_address=payload.get("ip_address"),
        location=payload.get("location"),
        country=payload.get("country"),
        channel=payload.get("channel"),
        client=client,
    )


_INT_FIELDS = (
    "tx_count_total",
    "out_count_total",
    "in_count_total",
    "velocity_count_1h",
    "velocity_count_24h",
    "outflow_count_1h",
    "outflow_count_24h",
    "inflow_count_1h",
    "inflow_count_24h",
    "device_count",
    "country_count",
    "location_switch_count",
    "country_switch_count",
)
_FLOAT_FIELDS = (
    "tx_amount_total",
    "out_amount_total",
    "in_amount_total",
    "velocity_amount_1h",
    "velocity_amount_24h",
    "outflow_amount_1h",
    "outflow_amount_24h",
    "inflow_amount_1h",
    "inflow_amount_24h",
    "passthrough_ratio_24h",
)
_STR_FIELDS = (
    "last_event_id",
    "last_transaction_id",
    "last_counterparty_id",
    "last_channel",
    "last_ip_address",
    "last_location",
    "previous_location",
    "last_country",
)
_BOOL_FIELDS = ("is_new_device", "geo_changed")


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _to_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    text = str(value).strip().lower()
    if text in {"1", "true"}:
        return True
    if text in {"0", "false"}:
        return False
    return None


def _decode_features(raw: dict[str, Any]) -> dict[str, Any]:
    features: dict[str, Any] = {}
    for field in _INT_FIELDS:
        features[field] = _to_int(raw.get(field), 0)
    for field in _FLOAT_FIELDS:
        features[field] = _to_float(raw.get(field), 0.0)
    for field in _STR_FIELDS:
        value = raw.get(field)
        features[field] = value if value not in (None, "") else None
    for field in _BOOL_FIELDS:
        features[field] = _to_bool(raw.get(field))
    features["last_device_id"] = raw.get("last_device_id") or None
    return features


async def _redis_now(client: Redis) -> float:
    try:
        seconds, micros = await client.time()
        return float(seconds) + float(micros) / 1_000_000.0
    except Exception:  # noqa: BLE001 - fallback only for clock read
        return time.time()


async def get_entity_features(
    org_id: Any,
    entity_id: Any,
    *,
    client: Redis | None = None,
    stale_seconds: int | None = None,
) -> dict[str, Any]:
    """Read one entity's online features with explicit freshness metadata.

    Never raises for an unavailable store: returns ``status="UNAVAILABLE"``,
    ``fresh=False`` and ``usable_for_scoring=False``. A key older than the
    freshness threshold returns ``status="STALE"`` and is not usable for
    scoring. A key with a different ``schema_version`` is rejected.
    """
    org_text = str(org_id).strip()
    entity_text = str(entity_id).strip()
    threshold = (
        int(stale_seconds)
        if stale_seconds is not None
        else int(settings.REDIS_FEATURE_STALE_SECONDS)
    )
    base: dict[str, Any] = {
        "status": "MISSING",
        "org_id": org_text,
        "entity_id": entity_text,
        "fresh": False,
        "stale": False,
        "usable_for_scoring": False,
        "freshness_age_seconds": None,
        "event_lag_seconds": None,
        "stale_after_seconds": threshold,
        "ttl_seconds": None,
        "schema_version": FEATURE_SCHEMA_VERSION,
        "observed_schema_version": None,
        "reads_enabled": feature_reads_enabled(),
        "features": {},
    }
    if not feature_store_enabled():
        base.update(
            {
                "status": "UNAVAILABLE",
                "reason": "FEATURE_STORE_DISABLED",
            }
        )
        return base
    if not org_text or not entity_text:
        base.update({"status": "MISSING", "reason": "invalid_entity"})
        return base

    key = _entity_key(org_text, entity_text)
    owned = client is None
    active = _new_client() if owned else client
    try:
        raw = await active.hgetall(key)
        if not raw:
            base["status"] = "MISSING"
            return base
        observed_schema = str(raw.get("schema_version") or "")
        base["observed_schema_version"] = observed_schema
        if observed_schema != str(FEATURE_SCHEMA_VERSION):
            base["status"] = "SCHEMA_MISMATCH"
            base["reason"] = (
                f"observed schema_version={observed_schema or 'missing'} "
                f"expected={FEATURE_SCHEMA_VERSION}"
            )
            return base
        now = await _redis_now(active)
        ttl_ms = await active.pttl(key)
        updated_epoch = _to_float(raw.get("updated_at"), math.nan)
        if not math.isfinite(updated_epoch):
            base["status"] = "STALE"
            base["stale"] = True
            base["reason"] = "missing_updated_at"
            return base
        last_event_epoch = _to_float(raw.get("last_event_at"), math.nan)
        age = max(0.0, now - updated_epoch)
        lag = max(0.0, now - last_event_epoch) if math.isfinite(last_event_epoch) else None
        stale = age > float(threshold)
        status = "STALE" if stale else "FRESH"
        fresh = not stale
        base.update(
            {
                "status": status,
                "fresh": fresh,
                "stale": stale,
                "usable_for_scoring": bool(fresh and feature_reads_enabled()),
                "freshness_age_seconds": round(age, 3),
                "event_lag_seconds": round(lag, 3) if lag is not None else None,
                "updated_at": _epoch_to_iso(updated_epoch),
                "last_event_at": _epoch_to_iso(last_event_epoch)
                if math.isfinite(last_event_epoch)
                else None,
                "ttl_seconds": max(0, int(ttl_ms // 1000)) if ttl_ms is not None and ttl_ms >= 0 else None,
                "reads_enabled": feature_reads_enabled(),
                "features": _decode_features(raw),
            }
        )
        return base
    except (RedisError, OSError, TimeoutError) as exc:
        base.update(
            {
                "status": "UNAVAILABLE",
                "reason": type(exc).__name__,
                "fresh": False,
                "usable_for_scoring": False,
                "features": {},
            }
        )
        return base
    finally:
        if owned:
            await _close_client(active)


def _is_entity_key(key: str) -> bool:
    parts = key.split(":")
    # {prefix parts}:{org}:{entity}:v{n}; auxiliary/idempotency keys have one
    # extra segment (devices, countries, outwin, outamt, inwin, inamt, idem).
    return len(parts) == len(_key_prefix().split(":")) + 3 and parts[-1] == f"v{FEATURE_SCHEMA_VERSION}"


async def feature_store_status(
    *, org_id: Any | None = None, client: Redis | None = None
) -> dict[str, Any]:
    """Return an honest, non-throwing health/freshness snapshot of the store."""
    threshold = int(settings.REDIS_FEATURE_STALE_SECONDS)
    status: dict[str, Any] = {
        "status": "DISABLED",
        "enabled": feature_store_enabled(),
        "reads_enabled": feature_reads_enabled(),
        "key_prefix": _key_prefix(),
        "schema_version": FEATURE_SCHEMA_VERSION,
        "ttl_seconds": int(settings.REDIS_FEATURE_TTL_SECONDS),
        "stale_after_seconds": threshold,
        "redis_version": None,
        "latency_ms": None,
        "sampled_entity_keys": 0,
        "fresh": 0,
        "stale": 0,
        "schema_mismatch": 0,
        "max_freshness_age_seconds": None,
        "max_event_lag_seconds": None,
        "scan_limit_reached": False,
        "reason": None,
    }
    if not feature_store_enabled():
        return status

    owned = client is None
    active = _new_client() if owned else client
    started = time.perf_counter()
    try:
        pong = await active.ping()
        if not pong:
            raise RedisError("ping failed")
        try:
            info = await active.info("server")
            status["redis_version"] = str(info.get("redis_version") or "") or None
        except Exception:  # noqa: BLE001 - INFO may be disabled; not fatal
            status["redis_version"] = None
        status["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)

        limit = max(1, int(settings.REDIS_FEATURE_SCAN_LIMIT))
        pattern = _entity_scan_pattern(org_id)
        entity_keys: list[str] = []
        cursor = 0
        while True:
            cursor, batch = await active.scan(cursor=cursor, match=pattern, count=200)
            for key in batch:
                if _is_entity_key(key) and key not in entity_keys:
                    entity_keys.append(key)
                    if len(entity_keys) >= limit:
                        status["scan_limit_reached"] = True
                        break
            if cursor == 0 or status["scan_limit_reached"]:
                break

        status["sampled_entity_keys"] = len(entity_keys)
        now = await _redis_now(active)
        fresh = 0
        stale = 0
        mismatch = 0
        max_age: float | None = None
        max_lag: float | None = None
        for start in range(0, len(entity_keys), 200):
            chunk = entity_keys[start : start + 200]
            pipe = active.pipeline(transaction=False)
            for key in chunk:
                pipe.hmget(key, "schema_version", "updated_at", "last_event_at")
            rows = await pipe.execute()
            for (schema, updated_raw, last_raw) in rows:
                if str(schema or "") != str(FEATURE_SCHEMA_VERSION):
                    mismatch += 1
                    continue
                updated_epoch = _to_float(updated_raw, math.nan)
                if not math.isfinite(updated_epoch):
                    stale += 1
                    continue
                age = max(0.0, now - updated_epoch)
                if age > float(threshold):
                    stale += 1
                else:
                    fresh += 1
                max_age = age if max_age is None else max(max_age, age)
                last_epoch = _to_float(last_raw, math.nan)
                if math.isfinite(last_epoch):
                    lag = max(0.0, now - last_epoch)
                    max_lag = lag if max_lag is None else max(max_lag, lag)
        status["fresh"] = fresh
        status["stale"] = stale
        status["schema_mismatch"] = mismatch
        status["max_freshness_age_seconds"] = round(max_age, 3) if max_age is not None else None
        status["max_event_lag_seconds"] = round(max_lag, 3) if max_lag is not None else None
        if mismatch > 0 or stale > 0:
            status["status"] = "DEGRADED"
        else:
            status["status"] = "OPERATIONAL"
        return status
    except (RedisError, OSError, TimeoutError) as exc:
        status.update(
            {
                "status": "UNAVAILABLE",
                "reason": type(exc).__name__,
                "fresh": 0,
                "stale": 0,
                "schema_mismatch": 0,
            }
        )
        return status
    finally:
        if owned:
            await _close_client(active)


async def clear_tenant_features(
    org_id: Any, *, client: Redis | None = None
) -> dict[str, Any]:
    """Delete one tenant's feature namespace with bounded SCAN (never KEYS)."""
    org_text = str(org_id).strip()
    if not org_text:
        raise ValueError("org_id is required")
    owned = client is None
    active = _new_client() if owned else client
    deleted = 0
    scanned = 0
    patterns = (_entity_scan_pattern(org_text), _idem_scan_pattern(org_text))
    try:
        for pattern in patterns:
            batch: list[str] = []
            async for key in active.scan_iter(match=pattern, count=200):
                scanned += 1
                batch.append(key)
                if len(batch) >= 200:
                    deleted += int(await active.delete(*batch))
                    batch = []
            if batch:
                deleted += int(await active.delete(*batch))
    except (RedisError, OSError, TimeoutError) as exc:
        raise FeatureStoreUnavailable(type(exc).__name__) from exc
    finally:
        if owned:
            await _close_client(active)
    return {
        "org_id": org_text,
        "scanned_keys": scanned,
        "deleted_keys": deleted,
        "patterns": list(patterns),
    }


__all__ = [
    "FEATURE_SCHEMA_VERSION",
    "FeatureStoreError",
    "FeatureStoreUnavailable",
    "apply_transaction_event",
    "apply_transaction_event_from_envelope",
    "clear_tenant_features",
    "feature_reads_enabled",
    "feature_store_enabled",
    "feature_store_status",
    "get_entity_features",
]
