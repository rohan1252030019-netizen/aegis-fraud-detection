"""AEGIS — XRP Ledger (XRPL) International Payment Ingestion Adapter.

Connects via ``xrpl-py`` JSON-RPC polling (``AccountTx``) or WebSocket subscription
(``Subscribe``) for configured accounts (defaulting to XRPL Testnet; Mainnet via ``.env``),
normalizes validated Payment transactions safely (using ``Decimal`` for issued tokens and
``delivered_amount`` to prevent partial-payment spoofing), enforces single-currency consistency
(``xrp_only`` or ``convert`` to a configurable reference currency), and routes cleaned rows
through ``DataQualityPipeline`` without modifying any downstream ML engine.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timezone
from decimal import Decimal, InvalidOperation
import random
from typing import Any, AsyncIterator, Mapping, Optional

import pandas as pd
from xrpl.asyncio.clients import AsyncJsonRpcClient, AsyncWebsocketClient
from xrpl.models.requests import AccountTx, ServerInfo, Subscribe
from xrpl.utils import drops_to_xrp, hex_to_str, ripple_time_to_datetime

from ml.preprocessing.pipeline import DataQualityPipeline, PreprocessingReport

XRPL_NETWORK_URLS: dict[str, dict[str, str]] = {
    "testnet": {
        "rpc": "https://s.altnet.rippletest.net:51234",
        "ws": "wss://s.altnet.rippletest.net:51233",
    },
    "mainnet": {
        "rpc": "https://xrplcluster.com",
        "ws": "wss://xrplcluster.com",
    },
}

DEFAULT_CONVERSION_RATES_TO_XRP: dict[str, Decimal] = {
    "XRP": Decimal("1"),
    "USD": Decimal("2.0"),
    "EUR": Decimal("2.17"),
    "GBP": Decimal("2.54"),
    "INR": Decimal("0.024"),
    "RLUSD": Decimal("2.0"),
}

_RATE_LIMIT_TOKENS = ("429", "slowdown", "toobusy", "ratelimit", "rate limit", "too many requests")


def decode_xrpl_currency(raw_currency: str) -> str:
    """Decode standard 3-char or 40-hex XRPL currency code cleanly."""
    code = (raw_currency or "").strip()
    if len(code) == 40:
        try:
            decoded = hex_to_str(code).rstrip("\x00").strip()
            if decoded:
                return decoded.upper()
        except Exception:
            pass
    return code.upper()


def ripple_epoch_to_iso8601(ripple_seconds: int | float) -> str:
    """Convert Ripple epoch integer seconds (epoch 2000-01-01T00:00:00Z) into UTC ISO-8601."""
    dt = ripple_time_to_datetime(int(ripple_seconds)).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_delivered_amount(tx_obj: Mapping[str, Any], meta_obj: Mapping[str, Any] | None) -> Any:
    """Prefer meta.delivered_amount / DeliveredAmount over raw tx.Amount (partial-payment guard)."""
    if meta_obj:
        if "delivered_amount" in meta_obj and meta_obj["delivered_amount"] is not None:
            return meta_obj["delivered_amount"]
        if "DeliveredAmount" in meta_obj and meta_obj["DeliveredAmount"] is not None:
            return meta_obj["DeliveredAmount"]
    return tx_obj.get("Amount")


def _parse_amount_and_currency(
    delivered_raw: Any,
    *,
    currency_mode: str = "xrp_only",
    reference_currency: str = "XRP",
    conversion_rates: Mapping[str, Decimal] | None = None,
) -> tuple[Decimal, str, str | None]:
    """Return `(amount_decimal, currency_code, skip_reason)`. Uses Decimal strictly for issued tokens."""
    if delivered_raw is None:
        return Decimal("0"), "", "missing_amount"

    mode = (currency_mode or "xrp_only").strip().lower()
    ref_curr = decode_xrpl_currency(reference_currency or "XRP")
    rates = conversion_rates or DEFAULT_CONVERSION_RATES_TO_XRP

    # Native XRP delivered as string or integer drops
    if isinstance(delivered_raw, (str, int)):
        try:
            xrp_val = drops_to_xrp(str(delivered_raw))
        except Exception:
            return Decimal("0"), "", "invalid_xrp_drops"
        if xrp_val <= 0:
            return Decimal("0"), "", "non_positive_amount"
        if mode == "xrp_only":
            return xrp_val, "XRP", None
        # Convert mode -> convert XRP into reference_currency if needed
        if ref_curr == "XRP":
            return xrp_val, "XRP", None
        xrp_rate = rates.get("XRP")
        ref_rate = rates.get(ref_curr)
        if xrp_rate is None or ref_rate is None or ref_rate <= 0:
            return Decimal("0"), "", "unmapped_conversion_rate"
        return (xrp_val * xrp_rate / ref_rate).quantize(Decimal("0.000001")), ref_curr, None

    # Issued token (IOU) dict: {"value": "125.50", "currency": "USD", "issuer": "..."}
    if isinstance(delivered_raw, Mapping):
        if mode == "xrp_only":
            return Decimal("0"), "", "skipped_non_xrp_iou"
        raw_val = delivered_raw.get("value")
        raw_curr = decode_xrpl_currency(str(delivered_raw.get("currency", "")))
        if not raw_curr or raw_val is None:
            return Decimal("0"), "", "invalid_iou_payload"
        try:
            iou_dec = Decimal(str(raw_val))
        except (InvalidOperation, ValueError):
            return Decimal("0"), "", "invalid_iou_decimal"
        if iou_dec <= 0:
            return Decimal("0"), "", "non_positive_amount"
        if raw_curr == ref_curr:
            return iou_dec, ref_curr, None
        src_rate = rates.get(raw_curr)
        dst_rate = rates.get(ref_curr, Decimal("1") if ref_curr == "XRP" else None)
        if src_rate is None or dst_rate is None or dst_rate <= 0:
            return Decimal("0"), "", "unmapped_conversion_rate"
        converted = (iou_dec * src_rate / dst_rate).quantize(Decimal("0.000001"))
        return converted, ref_curr, None

    return Decimal("0"), "", "unsupported_amount_type"


def map_xrpl_payment(
    entry: Mapping[str, Any],
    *,
    currency_mode: str = "xrp_only",
    reference_currency: str = "XRP",
    conversion_rates: Mapping[str, Decimal] | None = None,
    account_country_map: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Normalize an XRPL `account_tx` entry or WebSocket `transaction` message to AEGIS canonical fields.

    Supports both rippled/clio v1 (`tx`/`transaction`) and v2 (`tx_json`) formats.
    Returns `(mapped_record, skip_reason)`.
    """
    if entry.get("validated") is False:
        return None, "unvalidated"

    tx_obj = entry.get("tx_json") or entry.get("tx") or entry.get("transaction") or entry
    if not isinstance(tx_obj, Mapping):
        return None, "malformed_tx"

    if str(tx_obj.get("TransactionType", "")).strip() != "Payment":
        return None, "non_payment_tx"

    meta_obj = entry.get("meta") if isinstance(entry.get("meta"), Mapping) else entry.get("meta_data")
    if isinstance(meta_obj, Mapping):
        tx_res = str(meta_obj.get("TransactionResult", "tesSUCCESS"))
        if tx_res != "tesSUCCESS":
            return None, f"failed_result:{tx_res}"

    tx_hash = str(tx_obj.get("hash") or entry.get("hash") or "").strip()
    sender = str(tx_obj.get("Account") or "").strip()
    receiver = str(tx_obj.get("Destination") or "").strip()
    if not tx_hash or not sender or not receiver:
        return None, "missing_core_identifiers"

    raw_date = tx_obj.get("date")
    if raw_date is None:
        return None, "missing_ripple_timestamp"
    try:
        ts_iso = ripple_epoch_to_iso8601(raw_date)
    except Exception:
        return None, "invalid_ripple_timestamp"

    delivered_raw = _extract_delivered_amount(tx_obj, meta_obj if isinstance(meta_obj, Mapping) else None)
    amt_dec, curr_code, skip_reason = _parse_amount_and_currency(
        delivered_raw,
        currency_mode=currency_mode,
        reference_currency=reference_currency,
        conversion_rates=conversion_rates,
    )
    if skip_reason is not None:
        return None, skip_reason

    c_map = account_country_map or {}
    src_country = str(c_map.get(sender, "")).strip().upper() or None
    dst_country = str(c_map.get(receiver, "")).strip().upper() or None
    ledger_idx = _coerce_ledger_index(tx_obj.get("ledger_index") or entry.get("ledger_index"))

    record: dict[str, Any] = {
        "transaction_id": tx_hash,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": float(amt_dec),
        "currency": curr_code,
        "transaction_type": "PAYMENT",
        "timestamp": ts_iso,
        "channel": "XRPL",
    }
    if src_country:
        record["source_country"] = src_country
    if dst_country:
        record["destination_country"] = dst_country
    if ledger_idx > 0:
        record["_xrpl_ledger_index"] = ledger_idx

    return record, None


def _is_rate_limit_error(exc_or_msg: Any) -> bool:
    text = str(exc_or_msg).lower()
    return any(tok in text for tok in _RATE_LIMIT_TOKENS)


def _coerce_ledger_index(value: Any) -> int:
    """Tolerate ledger_index values such as ``\"validated\"`` without aborting a whole poll."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


@dataclass
class XrplAdapterConfig:
    network: str = "testnet"
    mode: str = "poll"  # "poll" | "subscribe"
    accounts: tuple[str, ...] = ()
    rpc_url: str = ""
    ws_url: str = ""
    currency_mode: str = "xrp_only"  # "xrp_only" | "convert"
    reference_currency: str = "XRP"
    conversion_rates_to_reference: dict[str, Decimal] = field(
        default_factory=lambda: dict(DEFAULT_CONVERSION_RATES_TO_XRP)
    )
    account_country_map: dict[str, str] = field(default_factory=dict)
    page_limit: int = 100
    max_pages_per_poll: int = 5
    max_rate_limit_retries: int = 4
    backoff_base_sec: float = 1.0
    backoff_max_sec: float = 60.0

    def resolved_rpc_url(self) -> str:
        if self.rpc_url.strip():
            return self.rpc_url.strip()
        net = (self.network or "testnet").strip().lower()
        return XRPL_NETWORK_URLS.get(net, XRPL_NETWORK_URLS["testnet"])["rpc"]

    def resolved_ws_url(self) -> str:
        if self.ws_url.strip():
            return self.ws_url.strip()
        net = (self.network or "testnet").strip().lower()
        return XRPL_NETWORK_URLS.get(net, XRPL_NETWORK_URLS["testnet"])["ws"]


@dataclass
class XrplPollResult:
    clean_df: pd.DataFrame
    quality_report: PreprocessingReport
    raw_fetched: int = 0
    payments_mapped: int = 0
    skipped_non_xrp: int = 0
    skipped_other: int = 0
    rate_limit_hits: int = 0
    updated_cursors: dict[str, tuple[int, Any]] = field(default_factory=dict)


class XrplIngestionAdapter:
    """Async XRPL adapter supporting JSON-RPC polling and WebSocket subscribe with backoff & cursors."""

    def __init__(self, config: XrplAdapterConfig | None = None):
        self.config = config or XrplAdapterConfig()
        self.pipeline = DataQualityPipeline()

    def _compute_backoff(self, attempt: int) -> float:
        base = max(0.05, float(self.config.backoff_base_sec))
        cap = max(base, float(self.config.backoff_max_sec))
        raw = min(cap, base * (2 ** max(0, attempt)))
        return round(raw * random.uniform(0.85, 1.15), 3)  # noqa: S311 - jitter, not cryptographic randomness

    async def _request_with_rate_limit_backoff(
        self,
        client: Any,
        request_obj: Any,
    ) -> tuple[Any, int]:
        rate_hits = 0
        for attempt in range(max(1, self.config.max_rate_limit_retries + 1)):
            try:
                resp = await client.request(request_obj)
            except Exception as exc:
                if _is_rate_limit_error(exc) and attempt < self.config.max_rate_limit_retries:
                    rate_hits += 1
                    await asyncio.sleep(self._compute_backoff(attempt))
                    continue
                raise

            # Check rippled JSON-RPC response-level rate limit errors
            is_err = (
                getattr(resp, "is_successful", None) is not None and not resp.is_successful()
            )
            if is_err:
                res_dict = getattr(resp, "result", {}) or {}
                err_msg = res_dict.get("error_message") or res_dict.get("error") or str(res_dict)
                if _is_rate_limit_error(err_msg) and attempt < self.config.max_rate_limit_retries:
                    rate_hits += 1
                    await asyncio.sleep(self._compute_backoff(attempt))
                    continue
                raise RuntimeError(f"XRPL JSON-RPC error: {err_msg}")

            return resp, rate_hits
        raise RuntimeError("XRPL request exceeded max rate-limit retries")

    def normalize_entries(
        self,
        entries: list[Mapping[str, Any]],
    ) -> tuple[pd.DataFrame, PreprocessingReport, dict[str, int]]:
        """Map raw XRPL Payment items, dedupe by hash, and validate through DataQualityPipeline."""
        mapped_rows: list[dict[str, Any]] = []
        seen_hashes: set[str] = set()
        stats = {
            "raw_fetched": len(entries),
            "payments_mapped": 0,
            "skipped_non_xrp": 0,
            "skipped_duplicate_hash": 0,
            "skipped_other": 0,
        }
        for item in entries:
            rec, skip_reason = map_xrpl_payment(
                item,
                currency_mode=self.config.currency_mode,
                reference_currency=self.config.reference_currency,
                conversion_rates=self.config.conversion_rates_to_reference,
                account_country_map=self.config.account_country_map,
            )
            if rec is None:
                if skip_reason == "skipped_non_xrp_iou":
                    stats["skipped_non_xrp"] += 1
                else:
                    stats["skipped_other"] += 1
                continue
            tx_id = rec["transaction_id"]
            if tx_id in seen_hashes:
                stats["skipped_duplicate_hash"] += 1
                continue
            seen_hashes.add(tx_id)
            rec.pop("_xrpl_ledger_index", None)
            mapped_rows.append(rec)

        stats["payments_mapped"] = len(mapped_rows)
        if not mapped_rows:
            return pd.DataFrame(), PreprocessingReport(summary="No eligible XRPL payments in batch."), stats

        clean_df, report = self.pipeline.process(mapped_rows)
        return clean_df, report, stats

    async def poll_accounts(
        self,
        *,
        cursors: Mapping[str, tuple[int, Any]] | None = None,
        client: Optional[Any] = None,
    ) -> XrplPollResult:
        """Poll configured XRPL accounts via JSON-RPC `account_tx`, resuming from saved cursors."""
        accounts = [str(a).strip() for a in self.config.accounts if str(a).strip()]
        if not accounts:
            return XrplPollResult(
                clean_df=pd.DataFrame(),
                quality_report=PreprocessingReport(summary="No XRPL accounts configured."),
            )

        cursor_map = dict(cursors or {})
        owns_client = client is None
        rpc_client = client or AsyncJsonRpcClient(self.config.resolved_rpc_url())

        all_entries: list[Mapping[str, Any]] = []
        updated_cursors: dict[str, tuple[int, Any]] = {}
        rate_limit_hits = 0

        try:
            for acc in accounts:
                last_ledger, marker = cursor_map.get(acc, (0, None))
                max_ledger = int(last_ledger or 0)
                cur_marker = marker
                ledger_min = max_ledger + 1 if (max_ledger > 0 and cur_marker is None) else -1

                for _page in range(max(1, self.config.max_pages_per_poll)):
                    req_kwargs: dict[str, Any] = {
                        "account": acc,
                        "limit": int(self.config.page_limit),
                        "forward": True,
                    }
                    if ledger_min > 0:
                        req_kwargs["ledger_index_min"] = ledger_min
                    if cur_marker is not None:
                        req_kwargs["marker"] = cur_marker

                    try:
                        resp, hits = await self._request_with_rate_limit_backoff(
                            rpc_client,
                            AccountTx(**req_kwargs),
                        )
                    except RuntimeError as exc:
                        # A saved cursor may advance to the node's latest reported
                        # ledger_index_max, which can momentarily be ahead of the
                        # next validated ledger. Asking for ledger_min > validated
                        # makes rippled return "Ledger range is invalid." Clamp the
                        # cursor to the currently validated ledger instead of failing.
                        if (
                            "ledger range is invalid" in str(exc).lower()
                            and ledger_min > 0
                            and cur_marker is None
                        ):
                            info_resp, info_hits = await self._request_with_rate_limit_backoff(
                                rpc_client, ServerInfo()
                            )
                            rate_limit_hits += info_hits
                            validated_seq = _coerce_ledger_index(
                                ((getattr(info_resp, "result", {}) or {}).get("info") or {})
                                .get("validated_ledger", {})
                                .get("seq")
                            )
                            if validated_seq > 0 and ledger_min > validated_seq:
                                max_ledger = validated_seq
                                break
                        raise
                    rate_limit_hits += hits
                    result = getattr(resp, "result", {}) or {}
                    txs = result.get("transactions") or []
                    for item in txs:
                        all_entries.append(item)
                        tx_obj = item.get("tx_json") or item.get("tx") or item.get("transaction") or item
                        idx_val = _coerce_ledger_index(
                            tx_obj.get("ledger_index") or item.get("ledger_index")
                        )
                        if idx_val > max_ledger:
                            max_ledger = idx_val

                    next_marker = result.get("marker")
                    ledger_max_resp = _coerce_ledger_index(result.get("ledger_index_max"))
                    if next_marker is None and ledger_max_resp > max_ledger:
                        max_ledger = ledger_max_resp
                    cur_marker = next_marker
                    if cur_marker is None:
                        break

                updated_cursors[acc] = (max_ledger, cur_marker)
        finally:
            if owns_client and hasattr(rpc_client, "close"):
                try:
                    await rpc_client.close()
                except Exception:
                    pass

        clean_df, report, stats = self.normalize_entries(all_entries)
        return XrplPollResult(
            clean_df=clean_df,
            quality_report=report,
            raw_fetched=stats["raw_fetched"],
            payments_mapped=stats["payments_mapped"],
            skipped_non_xrp=stats["skipped_non_xrp"],
            skipped_other=stats["skipped_other"],
            rate_limit_hits=rate_limit_hits,
            updated_cursors=updated_cursors,
        )

    async def stream_payments(
        self,
        *,
        stop_event: asyncio.Event | None = None,
        ws_client_factory: Any = None,
        on_reconnect: Any = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield mapped canonical XRPL Payment dicts from WebSocket Subscribe with reconnect backoff."""
        accounts = [str(a).strip() for a in self.config.accounts if str(a).strip()]
        if not accounts:
            return

        attempt = 0
        factory = ws_client_factory or (lambda: AsyncWebsocketClient(self.config.resolved_ws_url()))

        while stop_event is None or not stop_event.is_set():
            try:
                async with factory() as ws_client:
                    await ws_client.send(Subscribe(accounts=accounts))
                    attempt = 0
                    async for msg in ws_client:
                        if stop_event is not None and stop_event.is_set():
                            return
                        if not isinstance(msg, Mapping):
                            continue
                        if str(msg.get("type", "")).lower() != "transaction":
                            if _is_rate_limit_error(msg):
                                await asyncio.sleep(self._compute_backoff(attempt))
                                attempt += 1
                            continue
                        rec, _ = map_xrpl_payment(
                            msg,
                            currency_mode=self.config.currency_mode,
                            reference_currency=self.config.reference_currency,
                            conversion_rates=self.config.conversion_rates_to_reference,
                            account_country_map=self.config.account_country_map,
                        )
                        if rec is not None:
                            yield rec
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if stop_event is not None and stop_event.is_set():
                    return
                if on_reconnect is not None:
                    on_reconnect(exc, attempt)
                await asyncio.sleep(self._compute_backoff(attempt))
                attempt += 1
