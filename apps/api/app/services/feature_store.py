"""Phase 3 Redis online feature store.

Online entity state is maintained per ``(org_id, entity_id)`` in a versioned
Redis hash::

    aegis:feat:{org_id}:{entity_id}:v3

The v2 ``transactions`` table remains the source of truth. This store is a
derived, disposable projection of ``transaction.ingested`` events applied by
the outbox consumer (or by direct calls in tests). It is never the only copy.

Design invariants:

* **Versioned schema.** The key carries ``:v3`` and every hash stores
  ``schema_version=3``. A reader rejects a hash whose schema version does not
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

FEATURE_SCHEMA_VERSION = 3
# Ordered shortest -> longest; every window is materialised on both entities.
FEATURE_WINDOWS: tuple[tuple[str, int], ...] = (
    ("1m", 60),
    ("5m", 300),
    ("15m", 900),
    ("1h", 3600),
    ("6h", 21600),
    ("24h", 86400),
    ("7d", 604800),
    ("30d", 2592000),
)
FEATURE_WINDOW_1H_SECONDS = 3600
FEATURE_WINDOW_24H_SECONDS = 86400
FEATURE_MAX_WINDOW_SECONDS = max(seconds for _, seconds in FEATURE_WINDOWS)
DEFAULT_KEY_PREFIX = "aegis:feat"

# Keys (19):
#  1 idem
#  2 sender main hash
#  3 sender outbound sorted set
#  4 sender outbound amount hash
#  5 sender inbound sorted set
#  6 sender inbound amount hash
#  7 sender devices set
#  8 sender countries set
#  9 sender channels set
# 10 sender ips set
# 11 sender counterparties set
# 12 receiver main hash
# 13 receiver outbound sorted set
# 14 receiver outbound amount hash
# 15 receiver inbound sorted set
# 16 receiver inbound amount hash
# 17 receiver counterparties set
# 18 sender currencies set
# 19 receiver currencies set
#
# ARGV (23):
#  1 schema_version          13 last_event_id
#  2 event_time_epoch        14 event_id
#  3 amount                  15 sender_id
#  4 ttl_seconds             16 receiver_id
#  5 idem_ttl_seconds        17 transaction_id
#  6..13 window seconds      18 device_id
#  (1m,5m,15m,1h,6h,24h,    19 ip_address
#   7d,30d)                  20 location
#                            21 country
#                            22 channel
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
local window_seconds = {
  tonumber(ARGV[6]), tonumber(ARGV[7]), tonumber(ARGV[8]), tonumber(ARGV[9]),
  tonumber(ARGV[10]), tonumber(ARGV[11]), tonumber(ARGV[12]), tonumber(ARGV[13])
}
local window_names = {'1m', '5m', '15m', '1h', '6h', '24h', '7d', '30d'}
local event_id = ARGV[14]
local sender_id = ARGV[15]
local receiver_id = ARGV[16]
local tx_id = ARGV[17]
local device_id = ARGV[18]
local ip_address = ARGV[19]
local location = ARGV[20]
local country = ARGV[21]
local channel = ARGV[22]
local currency = ARGV[23]

local amount_str = string.format('%.6f', amount)
local now_str = string.format('%.6f', now)
local ev_str = string.format('%.6f', ev_time)

local cutoffs = {}
for i = 1, 8 do
  cutoffs[i] = now - window_seconds[i]
end
local max_cutoff = cutoffs[8]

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

-- One sorted-set read computes every wall-clock window for this entity:
-- counts, totals, max and population standard deviation of amounts.
local function windows_for(zkey, akey)
  local counts = {0, 0, 0, 0, 0, 0, 0, 0}
  local totals = {0, 0, 0, 0, 0, 0, 0, 0}
  local sumsqs = {0, 0, 0, 0, 0, 0, 0, 0}
  local maxes = {0, 0, 0, 0, 0, 0, 0, 0}
  local rows = redis.call('ZRANGEBYSCORE', zkey, '-inf', '+inf', 'WITHSCORES')
  for i = 1, #rows, 2 do
    local score = tonumber(rows[i + 1]) or 0
    local v = tonumber(redis.call('HGET', akey, rows[i]) or '0') or 0
    for w = 1, 8 do
      if score >= cutoffs[w] then
        counts[w] = counts[w] + 1
        totals[w] = totals[w] + v
        sumsqs[w] = sumsqs[w] + (v * v)
        if v > maxes[w] then maxes[w] = v end
      end
    end
  end
  local stds = {0, 0, 0, 0, 0, 0, 0, 0}
  for w = 1, 8 do
    if counts[w] > 0 then
      local mean = totals[w] / counts[w]
      local variance = (sumsqs[w] / counts[w]) - (mean * mean)
      if variance < 0 then variance = 0 end
      stds[w] = math.sqrt(variance)
    end
  end
  return counts, totals, maxes, stds
end

local function set_bounds(key, amount_value)
  local prev_last = tonumber(redis.call('HGET', key, 'last_event_at') or '')
  local prev_first = tonumber(redis.call('HGET', key, 'first_event_at') or '')
  if prev_last == nil then
    redis.call('HSET', key,
      'last_event_at', ev_str,
      'first_event_at', ev_str,
      'last_amount', amount_value,
      'inactivity_gap_seconds', '0',
      'is_reactivated', '0')
  else
    if ev_time > prev_last then
      local gap = ev_time - prev_last
      local reactivated = 0
      if gap >= 86400 then reactivated = 1 end
      redis.call('HSET', key,
        'previous_event_at', string.format('%.6f', prev_last),
        'last_event_at', ev_str,
        'last_amount', amount_value,
        'inactivity_gap_seconds', string.format('%.6f', gap),
        'is_reactivated', tostring(reactivated))
    end
    if prev_first == nil or ev_time < prev_first then
      redis.call('HSET', key, 'first_event_at', ev_str)
    end
  end
end

local function store_window_fields(key, counts, totals, maxes, stds, denom_counts, denom_totals, denom_maxes, denom_stds)
  for w = 1, 8 do
    local name = window_names[w]
    local avg = (counts[w] > 0 and (totals[w] / counts[w]) or 0)
    local denom_avg = (denom_counts[w] > 0 and (denom_totals[w] / denom_counts[w]) or 0)
    redis.call('HSET', key,
      'velocity_count_' .. name, tostring(counts[w]),
      'velocity_amount_' .. name, string.format('%.6f', totals[w]),
      'velocity_avg_amount_' .. name, string.format('%.6f', avg),
      'velocity_max_amount_' .. name, string.format('%.6f', maxes[w]),
      'velocity_std_amount_' .. name, string.format('%.6f', stds[w]),
      'inflow_count_' .. name, tostring(denom_counts[w]),
      'inflow_amount_' .. name, string.format('%.6f', denom_totals[w]),
      'inflow_avg_amount_' .. name, string.format('%.6f', denom_avg),
      'inflow_max_amount_' .. name, string.format('%.6f', denom_maxes[w]),
      'inflow_std_amount_' .. name, string.format('%.6f', denom_stds[w]),
      'outflow_count_' .. name, tostring(counts[w]),
      'outflow_amount_' .. name, string.format('%.6f', totals[w]),
      'outflow_avg_amount_' .. name, string.format('%.6f', avg),
      'outflow_max_amount_' .. name, string.format('%.6f', maxes[w]),
      'outflow_std_amount_' .. name, string.format('%.6f', stds[w]),
      'passthrough_ratio_' .. name,
        string.format('%.6f', (denom_totals[w] > 0 and (totals[w] / denom_totals[w]) or 0))
    )
  end
end

local sender_key = KEYS[2]
local sender_out = KEYS[3]
local sender_out_amt = KEYS[4]
local sender_in = KEYS[5]
local sender_in_amt = KEYS[6]
local sender_dev = KEYS[7]
local sender_ctry = KEYS[8]
local sender_chan = KEYS[9]
local sender_ips = KEYS[10]
local sender_cpty = KEYS[11]
local sender_currencies = KEYS[18]

prune(sender_out, sender_out_amt, max_cutoff)
prune(sender_in, sender_in_amt, max_cutoff)
add_event(sender_out, sender_out_amt, event_id, ev_str, amount_str)

local sout_c, sout_a, sout_m, sout_s = windows_for(sender_out, sender_out_amt)
local sin_c, sin_a, sin_m, sin_s = windows_for(sender_in, sender_in_amt)

redis.call('HINCRBY', sender_key, 'tx_count_total', 1)
redis.call('HINCRBYFLOAT', sender_key, 'tx_amount_total', amount_str)
redis.call('HINCRBY', sender_key, 'out_count_total', 1)
redis.call('HINCRBYFLOAT', sender_key, 'out_amount_total', amount_str)
local new_cpty = redis.call('SADD', sender_cpty, receiver_id)
redis.call('HSET', sender_key,
  'schema_version', schema,
  'entity_id', sender_id,
  'updated_at', now_str,
  'last_event_id', event_id,
  'last_transaction_id', tx_id,
  'last_counterparty_id', receiver_id,
  'unique_counterparties_total', tostring(redis.call('SCARD', sender_cpty)),
  'is_new_counterparty', tostring(new_cpty)
)
store_window_fields(sender_key, sout_c, sout_a, sout_m, sout_s, sin_c, sin_a, sin_m, sin_s)
set_bounds(sender_key, amount_str)

if channel ~= '' then
  local added_ch = redis.call('SADD', sender_chan, channel)
  local ch_count = redis.call('SCARD', sender_chan)
  redis.call('HSET', sender_key,
    'last_channel', channel,
    'channel_count', tostring(ch_count),
    'is_new_channel', tostring(added_ch)
  )
end
if ip_address ~= '' then
  local added_ip = redis.call('SADD', sender_ips, ip_address)
  local ip_count = redis.call('SCARD', sender_ips)
  redis.call('HSET', sender_key,
    'last_ip_address', ip_address,
    'ip_count', tostring(ip_count),
    'is_new_ip', tostring(added_ip)
  )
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
if currency ~= '' then
  local prev_curr = redis.call('HGET', sender_key, 'last_currency')
  local curr_changed = 0
  if prev_curr and prev_curr ~= '' and prev_curr ~= currency then
    curr_changed = 1
    redis.call('HSET', sender_key, 'previous_currency', prev_curr)
    redis.call('HINCRBY', sender_key, 'currency_switch_count', 1)
  end
  redis.call('SADD', sender_currencies, currency)
  local ccount_curr = redis.call('SCARD', sender_currencies)
  redis.call('HSET', sender_key,
    'last_currency', currency,
    'currency_count', tostring(ccount_curr),
    'currency_changed', tostring(curr_changed)
  )
end

local receiver_key = KEYS[12]
local receiver_out = KEYS[13]
local receiver_out_amt = KEYS[14]
local receiver_in = KEYS[15]
local receiver_in_amt = KEYS[16]
local receiver_cpty = KEYS[17]
local receiver_currencies = KEYS[19]

prune(receiver_out, receiver_out_amt, max_cutoff)
prune(receiver_in, receiver_in_amt, max_cutoff)
add_event(receiver_in, receiver_in_amt, event_id, ev_str, amount_str)

local rin_c, rin_a, rin_m, rin_s = windows_for(receiver_in, receiver_in_amt)
local rout_c, rout_a, rout_m, rout_s = windows_for(receiver_out, receiver_out_amt)

redis.call('HINCRBY', receiver_key, 'tx_count_total', 1)
redis.call('HINCRBYFLOAT', receiver_key, 'tx_amount_total', amount_str)
redis.call('HINCRBY', receiver_key, 'in_count_total', 1)
redis.call('HINCRBYFLOAT', receiver_key, 'in_amount_total', amount_str)
local new_rcpty = redis.call('SADD', receiver_cpty, sender_id)
redis.call('HSET', receiver_key,
  'schema_version', schema,
  'entity_id', receiver_id,
  'updated_at', now_str,
  'last_event_id', event_id,
  'last_transaction_id', tx_id,
  'last_counterparty_id', sender_id,
  'unique_counterparties_total', tostring(redis.call('SCARD', receiver_cpty)),
  'is_new_counterparty', tostring(new_rcpty)
)
-- velocity = outbound (existing receiver semantics); inflow = inbound.
store_window_fields(receiver_key, rout_c, rout_a, rout_m, rout_s, rin_c, rin_a, rin_m, rin_s)
set_bounds(receiver_key, amount_str)
if currency ~= '' then
  local prev_rcurr = redis.call('HGET', receiver_key, 'last_currency')
  local rchanged = 0
  if prev_rcurr and prev_rcurr ~= '' and prev_rcurr ~= currency then
    rchanged = 1
    redis.call('HSET', receiver_key, 'previous_currency', prev_rcurr)
    redis.call('HINCRBY', receiver_key, 'currency_switch_count', 1)
  end
  redis.call('SADD', receiver_currencies, currency)
  local rccount = redis.call('SCARD', receiver_currencies)
  redis.call('HSET', receiver_key,
    'last_currency', currency,
    'currency_count', tostring(rccount),
    'currency_changed', tostring(rchanged)
  )
end

redis.call('EXPIRE', sender_key, ttl)
redis.call('EXPIRE', receiver_key, ttl)
local aux = {
  KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7], KEYS[8], KEYS[9], KEYS[10], KEYS[11],
  KEYS[13], KEYS[14], KEYS[15], KEYS[16], KEYS[17], KEYS[18], KEYS[19]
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
    currency: str | None = None,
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
        _aux_key(org_text, sender, "channels"),
        _aux_key(org_text, sender, "ips"),
        _aux_key(org_text, sender, "counterparties"),
        _entity_key(org_text, receiver),
        _aux_key(org_text, receiver, "outwin"),
        _aux_key(org_text, receiver, "outamt"),
        _aux_key(org_text, receiver, "inwin"),
        _aux_key(org_text, receiver, "inamt"),
        _aux_key(org_text, receiver, "counterparties"),
        _aux_key(org_text, sender, "currencies"),
        _aux_key(org_text, receiver, "currencies"),
    ]
    args = [
        str(FEATURE_SCHEMA_VERSION),
        f"{event_time.timestamp():.6f}",
        format(amount_dec, "f"),
        str(ttl),
        str(idem_ttl),
        *(str(seconds) for _, seconds in FEATURE_WINDOWS),
        event_text,
        sender,
        receiver,
        str(transaction_id or ""),
        (device_id or "").strip(),
        (ip_address or "").strip(),
        (location or "").strip(),
        (country or "").strip(),
        (channel or "").strip(),
        (currency or "").strip().upper(),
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
        "entity_keys": [keys[1], keys[11]],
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
        currency=payload.get("currency"),
        client=client,
    )


_WINDOW_NAMES = tuple(name for name, _ in FEATURE_WINDOWS)
_INT_FIELDS = (
    "tx_count_total",
    "out_count_total",
    "in_count_total",
    "unique_counterparties_total",
    *(
        f"{prefix}_count_{name}"
        for name in _WINDOW_NAMES
        for prefix in ("velocity", "outflow", "inflow")
    ),
    "device_count",
    "country_count",
    "channel_count",
    "ip_count",
    "currency_count",
    "currency_switch_count",
    "location_switch_count",
    "country_switch_count",
)
_FLOAT_FIELDS = (
    "tx_amount_total",
    "out_amount_total",
    "in_amount_total",
    "last_amount",
    *(
        f"{prefix}_amount_{name}"
        for name in _WINDOW_NAMES
        for prefix in ("velocity", "outflow", "inflow")
    ),
    *(
        f"{prefix}_{stat}_amount_{name}"
        for name in _WINDOW_NAMES
        for prefix in ("velocity", "outflow", "inflow")
        for stat in ("avg", "max", "std")
    ),
    *(f"passthrough_ratio_{name}" for name in _WINDOW_NAMES),
    "inactivity_gap_seconds",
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
    "last_currency",
    "previous_currency",
)
_BOOL_FIELDS = (
    "is_new_device",
    "geo_changed",
    "is_new_channel",
    "is_new_ip",
    "is_reactivated",
    "is_new_counterparty",
    "currency_changed",
)
_CORE_FEATURE_FIELDS = (
    "tx_count_total",
    "tx_amount_total",
    "out_count_total",
    "out_amount_total",
    "in_count_total",
    "in_amount_total",
    "unique_counterparties_total",
    *(
        f"{prefix}_{kind}_{name}"
        for name in _WINDOW_NAMES
        for prefix in ("velocity", "outflow", "inflow")
        for kind in ("count", "amount", "avg_amount", "max_amount", "std_amount")
    ),
    *(f"passthrough_ratio_{name}" for name in _WINDOW_NAMES),
)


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
    # Historical-behaviour / cold-start derived signals (computed from stored
    # aggregates without changing raw storage). Preserve abstention: callers can
    # see cold-start/insufficient history instead of trusting a Z-score.
    avg30 = features.get("velocity_avg_amount_30d", 0.0) or 0.0
    std30 = features.get("velocity_std_amount_30d", 0.0) or 0.0
    last_amount = features.get("last_amount", 0.0) or 0.0
    features["amount_vs_30d_avg_ratio"] = (
        round(last_amount / avg30, 6) if avg30 > 0 else 0.0
    )
    features["amount_zscore_30d"] = (
        round((last_amount - avg30) / std30, 6) if std30 > 0 else 0.0
    )
    tx_total = int(features.get("tx_count_total", 0) or 0)
    features["is_cold_start"] = tx_total <= 1
    features["has_sufficient_history"] = tx_total >= 5
    present = sum(
        1 for field in _CORE_FEATURE_FIELDS if raw.get(field) not in (None, "")
    )
    features["feature_completeness"] = round(
        present / max(1, len(_CORE_FEATURE_FIELDS)), 4
    )
    # Legacy v2 hashes without currency fields are still readable; the schema
    # version check above only rejects mismatched hashes, so this stays safe.
    if features.get("last_currency") is None:
        features["last_currency"] = None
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
    # extra segment (devices, countries, channels, ips, counterparties, outwin,
    # outamt, inwin, inamt, idem).
    return len(parts) == len(_key_prefix().split(":")) + 3 and parts[-1] == f"v{FEATURE_SCHEMA_VERSION}"


async def compute_offline_entity_features(
    db,
    org_id: Any,
    entity_id: Any,
    *,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Compute the same rolling aggregates offline from SQL transactions.

    This is the batch/offline reference for parity checks. Window membership is
    evaluated at ``as_of`` (default now UTC) using transaction timestamps, with
    the same definitions as the Redis projection: velocity/outflow are the
    entity's outgoing transactions, inflow is incoming, passthrough is
    outflow/inflow, device/geo/ip counts come from the entity's outgoing rows,
    and ``unique_counterparties_total`` is the union across both roles.
    """
    import uuid as _uuid

    from sqlalchemy import or_, select

    from app.models.transaction import Transaction

    org_uuid = (
        org_id if isinstance(org_id, _uuid.UUID) else _uuid.UUID(str(org_id))
    )
    entity = str(entity_id).strip()
    if not entity:
        raise ValueError("entity_id is required")
    cutoff_time = _as_utc(as_of) if as_of is not None else datetime.now(timezone.utc)
    cutoff_epoch = cutoff_time.timestamp()

    rows = list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.org_id == org_uuid,
                    or_(
                        Transaction.sender_account_id == entity,
                        Transaction.receiver_account_id == entity,
                    ),
                )
                .order_by(Transaction.timestamp.asc(), Transaction.transaction_id.asc())
            )
        )
        .scalars()
        .all()
    )

    out_events: list[tuple[float, float]] = []
    in_events: list[tuple[float, float]] = []
    devices: set[str] = set()
    countries: set[str] = set()
    channels: set[str] = set()
    ips: set[str] = set()
    counterparties: set[str] = set()
    currencies: set[str] = set()
    currency_switches = 0
    last_currency: str | None = None
    last_amount = 0.0
    tx_count_total = 0
    tx_amount_total = 0.0
    out_count_total = 0
    out_amount_total = 0.0
    in_count_total = 0
    in_amount_total = 0.0

    for row in rows:
        ts = _as_utc(row.timestamp) if row.timestamp is not None else cutoff_time
        epoch = ts.timestamp()
        amount = float(row.amount or 0.0)
        sender_id = str(row.sender_account_id or "")
        receiver_id = str(row.receiver_account_id or "")
        meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
        currency = str(row.currency or "").strip().upper()
        is_sender = sender_id == entity
        is_receiver = receiver_id == entity
        if is_sender or is_receiver:
            last_amount = amount
            if currency:
                if last_currency is not None and last_currency != currency:
                    currency_switches += 1
                last_currency = currency
                currencies.add(currency)
        if is_sender:
            out_events.append((epoch, amount))
            out_count_total += 1
            out_amount_total += amount
            tx_count_total += 1
            tx_amount_total += amount
            counterparties.add(receiver_id)
            for target, key in (
                (devices, "device_id"),
                (countries, "country"),
                (channels, "channel"),
                (ips, "ip_address"),
            ):
                value = meta.get(key)
                if value is not None and str(value).strip():
                    target.add(str(value).strip())
        if is_receiver:
            in_events.append((epoch, amount))
            in_count_total += 1
            in_amount_total += amount
            tx_count_total += 1
            tx_amount_total += amount
            counterparties.add(sender_id)

    def _window_stats(
        events: list[tuple[float, float]], seconds: int
    ) -> dict[str, float]:
        values = [amount for epoch, amount in events if epoch >= cutoff_epoch - seconds]
        count = len(values)
        total = sum(values)
        if count:
            mean = total / count
            variance = sum(v * v for v in values) / count - mean * mean
            std = math.sqrt(max(0.0, variance))
            max_value = max(values)
        else:
            mean = 0.0
            std = 0.0
            max_value = 0.0
        return {
            "count": float(count),
            "amount": total,
            "avg": mean,
            "max": max_value,
            "std": std,
        }

    features: dict[str, Any] = {
        "tx_count_total": tx_count_total,
        "tx_amount_total": round(tx_amount_total, 6),
        "out_count_total": out_count_total,
        "out_amount_total": round(out_amount_total, 6),
        "in_count_total": in_count_total,
        "in_amount_total": round(in_amount_total, 6),
        "unique_counterparties_total": len(counterparties),
        "device_count": len(devices),
        "country_count": len(countries),
        "channel_count": len(channels),
        "ip_count": len(ips),
        "currency_count": len(currencies),
        "currency_switch_count": currency_switches,
        "last_currency": last_currency,
        "last_amount": round(last_amount, 6),
    }
    for name, seconds in FEATURE_WINDOWS:
        out_stats = _window_stats(out_events, seconds)
        in_stats = _window_stats(in_events, seconds)
        for prefix, stats in (("velocity", out_stats), ("outflow", out_stats), ("inflow", in_stats)):
            features[f"{prefix}_count_{name}"] = int(stats["count"])
            features[f"{prefix}_amount_{name}"] = round(stats["amount"], 6)
            features[f"{prefix}_avg_amount_{name}"] = round(stats["avg"], 6)
            features[f"{prefix}_max_amount_{name}"] = round(stats["max"], 6)
            features[f"{prefix}_std_amount_{name}"] = round(stats["std"], 6)
        features[f"passthrough_ratio_{name}"] = (
            round(out_stats["amount"] / in_stats["amount"], 6)
            if in_stats["amount"] > 0
            else 0.0
        )
    avg30 = features.get("velocity_avg_amount_30d", 0.0) or 0.0
    std30 = features.get("velocity_std_amount_30d", 0.0) or 0.0
    features["amount_vs_30d_avg_ratio"] = (
        round(last_amount / avg30, 6) if avg30 > 0 else 0.0
    )
    features["amount_zscore_30d"] = (
        round((last_amount - avg30) / std30, 6) if std30 > 0 else 0.0
    )
    features["is_cold_start"] = tx_count_total <= 1
    features["has_sufficient_history"] = tx_count_total >= 5
    return {
        "org_id": str(org_uuid),
        "entity_id": entity,
        "as_of": cutoff_time.isoformat(),
        "transactions_scanned": len(rows),
        "features": features,
    }


_PARITY_EXTRA_FIELDS = (
    "device_count",
    "country_count",
    "channel_count",
    "ip_count",
)
_PARITY_DERIVED_FIELDS = (
    "last_amount",
    "amount_vs_30d_avg_ratio",
    "amount_zscore_30d",
    "is_cold_start",
    "has_sufficient_history",
    "currency_count",
    "currency_switch_count",
    "last_currency",
)
_PARITY_COMPARED_FIELDS = (
    *_CORE_FEATURE_FIELDS,
    *_PARITY_EXTRA_FIELDS,
    *_PARITY_DERIVED_FIELDS,
)


async def compare_online_offline_features(
    db,
    org_id: Any,
    entity_id: Any,
    *,
    client: Redis | None = None,
    as_of: datetime | None = None,
    tolerance: float = 1e-3,
) -> dict[str, Any]:
    """Compare one entity's Redis online features with SQL offline features.

    Returns explicit ``MATCH`` / ``MISMATCH`` / online status (``MISSING``,
    ``STALE``, ``UNAVAILABLE``) and a bounded mismatch list. This is a parity
    diagnostic; it does not switch scoring to online reads.
    """
    online = await get_entity_features(org_id, entity_id, client=client)
    base: dict[str, Any] = {
        "org_id": online.get("org_id"),
        "entity_id": online.get("entity_id"),
        "online_status": online.get("status"),
        "freshness_age_seconds": online.get("freshness_age_seconds"),
        "tolerance": float(tolerance),
        "fields_compared": 0,
        "mismatch_count": 0,
        "mismatches": [],
    }
    if online.get("status") != "FRESH":
        return {
            **base,
            "status": online.get("status") or "UNAVAILABLE",
            "reason": online.get("reason") or "online state is not FRESH",
        }
    try:
        offline = await compute_offline_entity_features(
            db, org_id, entity_id, as_of=as_of
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic must not crash callers
        return {**base, "status": "UNAVAILABLE", "reason": type(exc).__name__}

    online_features = online.get("features") or {}
    offline_features = offline.get("features") or {}
    mismatches: list[dict[str, Any]] = []
    int_fields = set(_INT_FIELDS)
    float_fields = set(_FLOAT_FIELDS) | {
        "amount_vs_30d_avg_ratio",
        "amount_zscore_30d",
    }
    for field in _PARITY_COMPARED_FIELDS:
        offline_value = offline_features.get(field, 0)
        online_value = online_features.get(field)
        if field in int_fields:
            on_int = _to_int(online_value, 0)
            off_int = _to_int(offline_value, 0)
            if on_int != off_int:
                mismatches.append(
                    {
                        "field": field,
                        "online": on_int,
                        "offline": off_int,
                        "delta": on_int - off_int,
                    }
                )
        elif field in float_fields:
            on_float = _to_float(online_value, 0.0)
            off_float = _to_float(offline_value, 0.0)
            delta = on_float - off_float
            if abs(delta) > float(tolerance):
                mismatches.append(
                    {
                        "field": field,
                        "online": round(on_float, 6),
                        "offline": round(off_float, 6),
                        "delta": round(delta, 6),
                    }
                )
        else:
            if online_value != offline_value:
                mismatches.append(
                    {
                        "field": field,
                        "online": online_value,
                        "offline": offline_value,
                        "delta": None,
                    }
                )
    return {
        **base,
        "status": "MATCH" if not mismatches else "MISMATCH",
        "as_of": offline.get("as_of"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "transactions_scanned": int(offline.get("transactions_scanned") or 0),
        "fields_compared": len(_PARITY_COMPARED_FIELDS),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "feature_completeness": online_features.get("feature_completeness"),
        "online": {field: online_features.get(field) for field in _PARITY_COMPARED_FIELDS},
        "offline": {field: offline_features.get(field) for field in _PARITY_COMPARED_FIELDS},
    }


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
    "FEATURE_WINDOWS",
    "FeatureStoreError",
    "FeatureStoreUnavailable",
    "apply_transaction_event",
    "apply_transaction_event_from_envelope",
    "clear_tenant_features",
    "compare_online_offline_features",
    "compute_offline_entity_features",
    "feature_reads_enabled",
    "feature_store_enabled",
    "feature_store_status",
    "get_entity_features",
]
