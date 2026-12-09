"""AEGIS — Vectorized, Strictly Causal P0 Detection Signals & Feature Extensions (V2.1).

Covers:
1. F5 Windowed Passthrough (24h, 7d ratios + baseline Z-score using Core fields only)
2. Missing-column safety flags + Cold-start indicators (never coerces missing telemetry blindly)
3. F1 Account Balance Drain Ratio with explicit PRE_TX / POST_TX semantics flag
4. F2 Geo-Impossible Travel via location normalization + Haversine speed (no naive string compare)
5. F16 Time-windowed Shared IP Farm correlation with private/CGNAT skip + NAT allowlist
6. F3 Vectorized / O(N log N) Micro-Probe -> Spike detector (no quadratic nested loops)
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
import ipaddress
import json
import math
from pathlib import Path
import re
from typing import Any, Collection

import numpy as np
import pandas as pd

from ml.features.config_loader import load_detection_thresholds
from ml.features.privacy import mask_ja3_for_log

OPTIONAL_TELEMETRY_COLUMNS: tuple[str, ...] = (
    "device_id",
    "ip_address",
    "location",
    "country",
    "channel",
    "merchant_id",
    "beneficiary_id",
    "account_balance",
)

FEATURE_NAMES_V2_1_EXTRA: tuple[str, ...] = (
    # F5 Windowed Passthrough (3)
    "passthrough_ratio_24h",
    "passthrough_ratio_7d",
    "passthrough_baseline_zscore",
    # Cold-start & Telemetry Presence Flags (6)
    "is_cold_start",
    "has_device_telemetry",
    "has_ip_telemetry",
    "has_location_telemetry",
    "has_balance_telemetry",
    "has_channel_telemetry",
    # F1 Account Balance Drain & ATO Context (4)
    "balance_drain_ratio_max",
    "balance_drain_high_count",
    "is_new_device",
    "channel_switch_1h_count",
    # F2 Geo-Impossible Travel (3)
    "geo_max_implied_kmh",
    "geo_impossible_hops",
    "geo_unresolved_location_flag",
    # F16 Shared IP Time-Windowed Farm & Spoofing Turnover (5)
    "shared_ip_accounts_1h",
    "shared_ip_distinct_devices_1h",
    "ip_to_device_cardinality_ratio",
    "ip_turnover_24h",
    "device_turnover_24h",
    # F3 Vectorized Micro-Probe -> Spike (3)
    "probe_then_spike_ratio",
    "micro_probe_spike_count",
    "micro_tx_count_24h",
)

# Curated city/hub coordinate lookup (lat, lon) for deterministic offline geo-velocity checks.
# Unrecognized locations set geo_unresolved_location_flag=1.0 rather than raising false alerts.
_CITY_COORDS: dict[str, tuple[float, float]] = {
    "mumbai": (19.0760, 72.8777),
    "bombay": (19.0760, 72.8777),
    "bom": (19.0760, 72.8777),
    "pune": (18.5204, 73.8567),
    "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "del": (28.6139, 77.2090),
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "blr": (12.9716, 77.5946),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "kolkata": (22.5726, 88.3639),
    "ahmedabad": (23.0225, 72.5714),
    "jaipur": (26.9124, 75.7873),
    "dubai": (25.2048, 55.2708),
    "dxb": (25.2048, 55.2708),
    "singapore": (1.3521, 103.8198),
    "london": (51.5074, -0.1278),
    "lon": (51.5074, -0.1278),
    "new york": (40.7128, -74.0060),
    "nyc": (40.7128, -74.0060),
    "san francisco": (37.7749, -122.4194),
    "frankfurt": (50.1109, 8.6821),
    "tokyo": (35.6762, 139.6503),
    "sydney": (-33.8688, 151.2093),
    "toronto": (43.6532, -79.3832),
    "hong kong": (22.3193, 114.1694),
}

_LATLON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)\s*$")
_COUNTRY_SUFFIX_RE = re.compile(
    r"(?:,|\s|-)+(?:in|india|uk|gb|us|usa|ae|uae|sg|de|jp|au|ca|hk)\s*$",
    re.IGNORECASE,
)


def _cfg_default(key: str, fallback: Any) -> Any:
    return load_detection_thresholds().get(key, fallback)


@dataclass(frozen=True)
class P0Config:
    """Configurable thresholds and semantics for P0 fraud signals loaded from YAML defaults."""

    cold_start_min_tx: int = field(default_factory=lambda: int(_cfg_default("cold_start_min_tx", 3)))
    balance_semantics: str = field(
        default_factory=lambda: "PRE_TX" if bool(_cfg_default("balance_is_pre_tx", True)) else "POST_TX"
    )
    balance_drain_alert_ratio: float = field(
        default_factory=lambda: float(_cfg_default("balance_drain_alert_ratio", 0.85))
    )
    geo_max_speed_kmh: float = field(default_factory=lambda: float(_cfg_default("geo_max_speed_kmh", 900.0)))
    geo_min_distance_km: float = field(default_factory=lambda: float(_cfg_default("geo_min_distance_km", 50.0)))
    shared_ip_window_sec: float = field(default_factory=lambda: float(_cfg_default("shared_ip_window_sec", 3600.0)))
    shared_ip_min_accounts: int = field(default_factory=lambda: int(_cfg_default("shared_ip_min_accounts", 3)))
    shared_ip_allowlist: frozenset[str] = field(
        default_factory=lambda: frozenset(str(x) for x in (_cfg_default("shared_ip_allowlist", []) or []))
    )
    shared_ip_skip_private_and_cgnat: bool = field(
        default_factory=lambda: bool(_cfg_default("shared_ip_skip_private_and_cgnat", True))
    )
    probe_max_amount: float = field(default_factory=lambda: float(_cfg_default("probe_max_amount", 25.0)))
    probe_spike_window_sec: float = field(default_factory=lambda: float(_cfg_default("probe_spike_window_sec", 3600.0)))
    probe_min_ratio: float = field(default_factory=lambda: float(_cfg_default("probe_min_ratio", 20.0)))
    probe_min_spike_amount: float = field(default_factory=lambda: float(_cfg_default("probe_min_spike_amount", 500.0)))
    enable_ja3_signal: bool = False
    ja3_shared_window_sec: float = 3600.0
    ja3_shared_min_accounts: int = 3
    ja3_rotation_window_sec: float = 3600.0
    ja3_rotation_min_distinct: int = 4
    ja3_config_path: str = ""


_JA3_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


def normalize_valid_ja3(raw: Any) -> str:
    """Return strict 32-char lowercase hex JA3 hash, or empty string if invalid/absent."""
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return ""
    val = str(raw).strip()
    return val if _JA3_HEX_RE.fullmatch(val) else ""


@lru_cache(maxsize=4)
def _load_ja3_catalog_cached(resolved_path: str) -> tuple[dict[str, str], frozenset[str]]:
    path = Path(resolved_path)
    if not path.exists():
        return {}, frozenset()
    data = json.loads(path.read_text(encoding="utf-8"))
    auto_raw = data.get("known_automation_ja3") or {}
    allow_raw = data.get("popular_browser_allowlist") or []
    auto_map = {
        k_norm: str(desc)
        for k, desc in auto_raw.items()
        if (k_norm := normalize_valid_ja3(k))
    }
    allow_set = frozenset(h_norm for h in allow_raw if (h_norm := normalize_valid_ja3(h)))
    return auto_map, allow_set


def load_ja3_catalog(config_path: str | None = None) -> tuple[dict[str, str], frozenset[str]]:
    """Load configurable JA3 automation list & popular browser allowlist from JSON."""
    target = (
        Path(config_path).resolve()
        if config_path and str(config_path).strip()
        else Path(__file__).resolve().parents[2] / "config" / "ja3_fingerprints.json"
    )
    return _load_ja3_catalog_cached(str(target))


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _series_to_epoch_sec(ts_series: pd.Series) -> np.ndarray:
    """Convert any datetime64[ns/us/ms/s, tz] Series reliably into int64 Unix seconds."""
    if ts_series.empty:
        return np.empty(0, dtype=np.int64)
    return ts_series.dt.as_unit("ns").astype("int64").to_numpy(dtype=np.int64) // 10**9


def _clean_nonempty(series: pd.Series) -> pd.Series:
    """Return string values with genuine null/empty/sentinel markers excluded as empty ''."""
    if series.empty:
        return pd.Series("", index=series.index, dtype="object")
    mask = series.notna()
    out = pd.Series("", index=series.index, dtype="object")
    vals = series[mask].astype(str).str.strip()
    invalid = vals.str.lower().isin({"", "nan", "none", "null", "na", "unknown"})
    out.loc[mask] = vals.where(~invalid, "")
    return out


def resolve_location_coords(raw: Any) -> tuple[tuple[float, float] | None, str]:
    """Normalize free-text city labels or coordinate strings to (lat, lon) if resolvable."""
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return None, ""
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "null", "na", "unknown"}:
        return None, ""

    m = _LATLON_RE.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            return (lat, lon), f"{lat:.4f},{lon:.4f}"

    norm = re.sub(r"\s+", " ", _COUNTRY_SUFFIX_RE.sub("", text.lower())).strip(" ,.-")
    if norm in _CITY_COORDS:
        return _CITY_COORDS[norm], norm
    # Fallback: first comma token e.g. "Mumbai, Maharashtra, India" -> "mumbai"
    first_tok = norm.split(",")[0].strip()
    if first_tok in _CITY_COORDS:
        return _CITY_COORDS[first_tok], first_tok
    return None, norm


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute exact spherical Haversine distance in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def is_eligible_public_ip(
    raw_ip: str,
    *,
    allowlist: Collection[str] = (),
    skip_private_and_cgnat: bool = True,
) -> bool:
    """Return True if IP is valid and should participate in Shared IP clustering."""
    val = (raw_ip or "").strip()
    if not val or val in allowlist:
        return False
    try:
        ip_obj = ipaddress.ip_address(val)
    except ValueError:
        return False
    if ip_obj.version == 4 and ip_obj in _CGNAT_NET and skip_private_and_cgnat:
        return False
    if skip_private_and_cgnat and (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
    ):
        return False
    return True


def build_shared_ip_context(
    clean_df: pd.DataFrame,
    *,
    cfg: P0Config | None = None,
) -> dict[str, tuple[int, int]]:
    """Precompute time-windowed max peer accounts & distinct devices per account in O(N log N).

    Scans sorted transactions grouped by eligible public IP address via a two-pointer
    sliding window (`cfg.shared_ip_window_sec`). Skips private/CGNAT/allowlisted IPs.
    Returns mapping: account_id -> (max_distinct_accounts_in_win, max_distinct_devices_in_win).
    """
    c = cfg or P0Config()
    if clean_df is None or clean_df.empty or "ip_address" not in clean_df.columns:
        return {}

    ips = _clean_nonempty(clean_df["ip_address"])
    valid_mask = ips != ""
    if not valid_mask.any():
        return {}

    if "ts" in clean_df.columns:
        sub = clean_df.loc[valid_mask, ["sender_account_id", "ts"]].copy()
    elif "timestamp" in clean_df.columns:
        sub = clean_df.loc[valid_mask, ["sender_account_id"]].copy()
        sub["ts"] = pd.to_datetime(clean_df.loc[valid_mask, "timestamp"], errors="coerce", utc=True)
    else:
        return {}
    sub["_ip"] = ips.loc[valid_mask]
    if "device_id" in clean_df.columns:
        sub["_dev"] = _clean_nonempty(clean_df.loc[valid_mask, "device_id"])
    else:
        sub["_dev"] = ""
    sub = sub.dropna(subset=["ts"])
    if sub.empty:
        return {}

    eligible_ips = {
        ip
        for ip in sub["_ip"].unique()
        if is_eligible_public_ip(
            str(ip),
            allowlist=c.shared_ip_allowlist,
            skip_private_and_cgnat=c.shared_ip_skip_private_and_cgnat,
        )
    }
    if not eligible_ips:
        return {}

    sub = sub[sub["_ip"].isin(eligible_ips)].sort_values("ts", kind="mergesort")
    ts_all = _series_to_epoch_sec(sub["ts"])
    sub["_ts_sec"] = ts_all

    result: dict[str, tuple[int, int]] = {}
    win_sec = int(max(1.0, c.shared_ip_window_sec))

    for _ip_val, grp in sub.groupby("_ip", sort=False):
        if grp["sender_account_id"].nunique() < c.shared_ip_min_accounts:
            continue
        t_arr = grp["_ts_sec"].to_numpy(dtype=np.int64)
        a_arr = grp["sender_account_id"].astype(str).tolist()
        d_arr = grp["_dev"].astype(str).tolist()

        acc_counts: dict[str, int] = {}
        dev_counts: dict[str, int] = {}
        left = 0
        for right in range(len(t_arr)):
            ra = a_arr[right]
            acc_counts[ra] = acc_counts.get(ra, 0) + 1
            rd = d_arr[right]
            if rd:
                dev_counts[rd] = dev_counts.get(rd, 0) + 1

            while t_arr[right] - t_arr[left] > win_sec:
                la = a_arr[left]
                acc_counts[la] -= 1
                if acc_counts[la] <= 0:
                    del acc_counts[la]
                ld = d_arr[left]
                if ld:
                    dev_counts[ld] -= 1
                    if dev_counts[ld] <= 0:
                        del dev_counts[ld]
                left += 1

            n_acc = len(acc_counts)
            if n_acc >= c.shared_ip_min_accounts:
                n_dev = len(dev_counts)
                # Cardinality condition: either >= min_accounts spoofed devices OR no device telemetry present
                if n_dev >= c.shared_ip_min_accounts or n_dev == 0:
                    for active_acc in acc_counts:
                        prev_a, prev_d = result.get(active_acc, (0, 0))
                        if n_acc > prev_a or (n_acc == prev_a and n_dev > prev_d):
                            result[active_acc] = (n_acc, n_dev)
    return result


def build_shared_ja3_context(
    clean_df: pd.DataFrame,
    *,
    cfg: P0Config | None = None,
) -> dict[str, tuple[int, str]]:
    """Precompute time-windowed max distinct accounts sharing a non-browser JA3 hash per tenant df.

    Popular browser JA3 hashes from `ja3_fingerprints.json` are excluded to avoid false positives.
    Returns mapping: account_id -> (max_distinct_accounts_in_win, masked_ja3_token).
    """
    c = cfg or P0Config()
    if not c.enable_ja3_signal or clean_df is None or clean_df.empty or "ja3_hash" not in clean_df.columns:
        return {}

    ja3_vals = clean_df["ja3_hash"].map(normalize_valid_ja3)
    valid_mask = ja3_vals != ""
    if not valid_mask.any():
        return {}

    if "ts" in clean_df.columns:
        sub = clean_df.loc[valid_mask, ["sender_account_id", "ts"]].copy()
    elif "timestamp" in clean_df.columns:
        sub = clean_df.loc[valid_mask, ["sender_account_id"]].copy()
        sub["ts"] = pd.to_datetime(clean_df.loc[valid_mask, "timestamp"], errors="coerce", utc=True)
    else:
        return {}

    _, browser_allowlist = load_ja3_catalog(c.ja3_config_path or None)
    sub["_ja3"] = ja3_vals.loc[valid_mask]
    sub = sub[~sub["_ja3"].isin(browser_allowlist)].dropna(subset=["ts"]).sort_values("ts", kind="mergesort")
    if sub.empty:
        return {}

    sub["_ts_sec"] = _series_to_epoch_sec(sub["ts"])
    win_sec = int(max(1.0, c.ja3_shared_window_sec))
    result: dict[str, tuple[int, str]] = {}

    for ja3_hex, grp in sub.groupby("_ja3", sort=False):
        if grp["sender_account_id"].nunique() < c.ja3_shared_min_accounts:
            continue
        t_arr = grp["_ts_sec"].to_numpy(dtype=np.int64)
        a_arr = grp["sender_account_id"].astype(str).tolist()
        acc_counts: dict[str, int] = {}
        left = 0
        masked = mask_ja3_for_log(str(ja3_hex))
        for right in range(len(t_arr)):
            ra = a_arr[right]
            acc_counts[ra] = acc_counts.get(ra, 0) + 1
            while t_arr[right] - t_arr[left] > win_sec:
                la = a_arr[left]
                acc_counts[la] -= 1
                if acc_counts[la] <= 0:
                    del acc_counts[la]
                left += 1
            n_acc = len(acc_counts)
            if n_acc >= c.ja3_shared_min_accounts:
                for active_acc in acc_counts:
                    prev_a, _ = result.get(active_acc, (0, ""))
                    if n_acc > prev_a:
                        result[active_acc] = (n_acc, masked)
    return result


def compute_probe_spike_metrics(
    s_ts_sec: np.ndarray,
    s_amt: np.ndarray,
    *,
    probe_max_amount: float = 25.0,
    spike_window_sec: float = 3600.0,
    min_ratio: float = 20.0,
    min_spike_amount: float = 500.0,
) -> tuple[float, int]:
    """Strictly O(N log N) micro-probe -> large spike detector using np.searchsorted + sparse/deque scan.

    Expects `s_ts_sec` sorted ascending. Finds max (later_amount / max(probe_amount, 1.0))
    within `(ts[i], ts[i] + spike_window_sec]` across all outbound probe rows without O(N^2) loops.
    """
    n = len(s_ts_sec)
    if n < 2:
        return 1.0, 0

    probe_mask = (s_amt > 0.0) & (s_amt <= probe_max_amount)
    if not np.any(probe_mask):
        return 1.0, 0

    # Vectorized window end indices via searchsorted: O(N log N)
    ends = np.searchsorted(s_ts_sec, s_ts_sec + spike_window_sec, side="right")

    # Offline maximum over variable sliding intervals [i+1 .. ends[i]) in O(N) amortized time
    # Using backward pointer + monotonic deque over intervals whose right endpoint is non-decreasing.
    max_later = np.zeros(n, dtype=float)
    dq: deque[int] = deque()
    r_ptr = 0
    for i in range(n):
        target_end = int(ends[i])
        while r_ptr < target_end:
            val = float(s_amt[r_ptr])
            while dq and s_amt[dq[-1]] <= val:
                dq.pop()
            dq.append(r_ptr)
            r_ptr += 1
        while dq and dq[0] <= i:
            dq.popleft()
        if dq:
            max_later[i] = float(s_amt[dq[0]])

    probe_idx = np.flatnonzero(probe_mask)
    later_vals = max_later[probe_idx]
    probe_vals = np.maximum(s_amt[probe_idx], 1.0)
    ratios = later_vals / probe_vals
    best_ratio = float(np.max(ratios)) if ratios.size else 1.0
    spike_hits = int(np.sum((ratios >= min_ratio) & (later_vals >= min_spike_amount)))
    return round(min(best_ratio, 10000.0), 4), spike_hits


def compute_account_p0_signals(
    account_id: str,
    acc_txs: pd.DataFrame,
    send_rows: pd.DataFrame,
    recv_rows: pd.DataFrame,
    *,
    as_of: datetime | None = None,
    shared_ip_stats: tuple[int, int] | None = None,
    shared_ja3_stats: tuple[int, str] | None = None,
    cfg: P0Config | None = None,
) -> dict[str, Any]:
    """Compute all 19 V2.1 P0 features + explainable rule metadata strictly causally."""
    c = cfg or P0Config()
    zero_feats = {name: 0.0 for name in FEATURE_NAMES_V2_1_EXTRA}
    zero_feats["is_cold_start"] = 1.0
    zero_feats["probe_then_spike_ratio"] = 1.0

    if acc_txs is None or acc_txs.empty:
        return {"features": zero_feats, "has_telemetry": {}}

    # Reference time MUST be explicit `as_of` if supplied (prevents future anchor leakage)
    if as_of is not None:
        ref_ts = pd.Timestamp(as_of)
        if ref_ts.tzinfo is None:
            ref_ts = ref_ts.tz_localize("UTC")
    else:
        ref_ts = acc_txs["ts"].max()

    ref_sec = float(ref_ts.timestamp())

    s_ts = _series_to_epoch_sec(send_rows["ts"]).astype(np.float64) if not send_rows.empty else np.empty(0)
    s_amt = send_rows["amount"].to_numpy(dtype=float) if not send_rows.empty else np.empty(0)
    r_ts = _series_to_epoch_sec(recv_rows["ts"]).astype(np.float64) if not recv_rows.empty else np.empty(0)
    r_amt = recv_rows["amount"].to_numpy(dtype=float) if not recv_rows.empty else np.empty(0)

    # 1. F5 Windowed Passthrough (24h, 7d) relative to ref_sec
    def _window_ratio(win_sec: float) -> tuple[float, float, float]:
        cut = ref_sec - win_sec
        sw = float(np.sum(s_amt[s_ts >= cut])) if len(s_amt) else 0.0
        rw = float(np.sum(r_amt[r_ts >= cut])) if len(r_amt) else 0.0
        if sw <= 0.0 or rw <= 0.0:
            return 0.0, sw, rw
        return float(sw / (rw + 1e-6)), sw, rw

    ratio_24h, s24, r24 = _window_ratio(86400.0)
    ratio_7d, s7d, r7d = _window_ratio(7 * 86400.0)

    # Historical daily passthrough ratios strictly prior to the 7d window
    base_cut = ref_sec - 7 * 86400.0
    baseline_zscore = 0.0
    hist_s_mask = s_ts < base_cut
    hist_r_mask = r_ts < base_cut
    if np.any(hist_s_mask) and np.any(hist_r_mask) and r7d > 0.0:
        # Bucket historical flows into 24h bins strictly before ref_sec - 7d
        s_bins = np.floor(s_ts[hist_s_mask] / 86400.0).astype(np.int64)
        r_bins = np.floor(r_ts[hist_r_mask] / 86400.0).astype(np.int64)
        all_days = np.unique(np.concatenate([s_bins, r_bins]))
        daily_ratios = []
        for d_idx in all_days:
            ds = float(np.sum(s_amt[hist_s_mask][s_bins == d_idx]))
            dr = float(np.sum(r_amt[hist_r_mask][r_bins == d_idx]))
            if ds > 0.0 or dr > 0.0:
                daily_ratios.append(ds / (dr + 1.0))
        if len(daily_ratios) >= 3:
            mu = float(np.mean(daily_ratios))
            sd = max(0.05, float(np.std(daily_ratios, ddof=0)))
            baseline_zscore = round(float(np.clip((ratio_7d - mu) / sd, -10.0, 20.0)), 4)

    # 2. Cold start & non-empty telemetry presence flags
    n_total = len(acc_txs)
    is_cold_start = 1.0 if n_total < c.cold_start_min_tx else 0.0

    def _has_col_values(col: str) -> bool:
        if col not in acc_txs.columns:
            return False
        if col == "account_balance":
            vals = pd.to_numeric(acc_txs[col], errors="coerce")
            return bool((vals.notna() & (vals > 0)).any())
        return bool((_clean_nonempty(acc_txs[col]) != "").any())

    has_dev = _has_col_values("device_id")
    has_ip = _has_col_values("ip_address")
    has_loc = _has_col_values("location")
    has_bal = _has_col_values("account_balance")
    has_chan = _has_col_values("channel")

    # 3. F1 Account Balance Drain Ratio (strictly outbound sends)
    drain_max = 0.0
    drain_high_cnt = 0
    if not send_rows.empty and "account_balance" in send_rows.columns:
        bal = pd.to_numeric(send_rows["account_balance"], errors="coerce").to_numpy(dtype=float)
        amt = pd.to_numeric(send_rows["amount"], errors="coerce").to_numpy(dtype=float)
        if str(c.balance_semantics).upper() == "POST_TX":
            denom = bal + amt
        else:
            denom = bal
        valid = np.isfinite(bal) & np.isfinite(amt) & (denom > 0.0) & (amt > 0.0)
        if np.any(valid):
            ratios = np.clip(amt[valid] / denom[valid], 0.0, 1.0)
            drain_max = round(float(np.max(ratios)), 4)
            drain_high_cnt = int(np.sum(ratios >= c.balance_drain_alert_ratio))

    # Channel switches within 1h window (on outbound/account transactions)
    chan_switch_1h = 0
    if has_chan and len(acc_txs) >= 2:
        chans = _clean_nonempty(acc_txs["channel"]).tolist()
        t_secs = _series_to_epoch_sec(acc_txs["ts"])
        for i in range(1, len(chans)):
            if chans[i] and chans[i - 1] and chans[i] != chans[i - 1] and (t_secs[i] - t_secs[i - 1]) <= 3600:
                chan_switch_1h += 1

    # 4. F2 Geo-Impossible Travel (Haversine km / implied km/h + device continuity)
    max_kmh = 0.0
    geo_hops = 0
    geo_unresolved = 0.0
    same_device_travel = False
    if has_loc:
        raw_locs = _clean_nonempty(acc_txs["location"]).tolist()
        t_secs = _series_to_epoch_sec(acc_txs["ts"])
        hop_devs = (
            _clean_nonempty(acc_txs["device_id"]).tolist()
            if "device_id" in acc_txs.columns
            else [""] * len(acc_txs)
        )
        prev_coord: tuple[float, float] | None = None
        prev_ts: int = 0
        prev_hop_dev: str = ""
        for idx_l, raw_l in enumerate(raw_locs):
            if not raw_l:
                continue
            coord, _norm = resolve_location_coords(raw_l)
            if coord is None:
                geo_unresolved = 1.0
                continue
            cur_dev = hop_devs[idx_l] if idx_l < len(hop_devs) else ""
            if prev_coord is not None:
                dist = haversine_km(prev_coord[0], prev_coord[1], coord[0], coord[1])
                dt_hrs = max(1.0 / 3600.0, (int(t_secs[idx_l]) - prev_ts) / 3600.0)
                if dist >= c.geo_min_distance_km:
                    kmh = dist / dt_hrs
                    max_kmh = max(max_kmh, kmh)
                    if kmh > c.geo_max_speed_kmh:
                        geo_hops += 1
                        if cur_dev and prev_hop_dev and cur_dev == prev_hop_dev:
                            same_device_travel = True
            prev_coord = coord
            prev_ts = int(t_secs[idx_l])
            prev_hop_dev = cur_dev

    # 5. F16 Shared IP Time-Windowed Farm & 24h Device/IP Turnover
    shared_ip_accs, shared_ip_devs = shared_ip_stats if shared_ip_stats else (0, 0)
    ip_to_dev_ratio = (
        round(float(shared_ip_accs) / float(max(1, shared_ip_devs)), 4)
        if shared_ip_accs > 0
        else 0.0
    )
    all_tx_ts = _series_to_epoch_sec(acc_txs["ts"]).astype(np.float64)
    win_24h_mask = all_tx_ts >= (ref_sec - 86400.0)
    if has_ip and "ip_address" in acc_txs.columns:
        ip_vals_24h = [v for v in _clean_nonempty(acc_txs.loc[win_24h_mask, "ip_address"]).tolist() if v]
        ip_turn_24h = float(len(set(ip_vals_24h)))
    else:
        ip_turn_24h = 0.0

    is_new_dev = 0.0
    if has_dev and "device_id" in acc_txs.columns:
        dev_vals_all = [v for v in _clean_nonempty(acc_txs["device_id"]).tolist() if v]
        dev_vals_24h = [v for v in _clean_nonempty(acc_txs.loc[win_24h_mask, "device_id"]).tolist() if v]
        dev_turn_24h = float(len(set(dev_vals_24h)))
        if len(dev_vals_all) >= 2 and dev_vals_all[-1] not in set(dev_vals_all[:-1]):
            is_new_dev = 1.0
    else:
        dev_turn_24h = 0.0

    # 6. F3 Vectorized Micro-Probe -> Spike + 24h micro-tx count
    probe_ratio, probe_spikes = compute_probe_spike_metrics(
        s_ts,
        s_amt,
        probe_max_amount=c.probe_max_amount,
        spike_window_sec=c.probe_spike_window_sec,
        min_ratio=c.probe_min_ratio,
        min_spike_amount=c.probe_min_spike_amount,
    )
    micro_24h_mask = (s_ts >= (ref_sec - 86400.0)) & (s_amt > 0.0) & (s_amt <= c.probe_max_amount)
    micro_tx_cnt_24h = float(np.sum(micro_24h_mask)) if len(s_ts) else 0.0

    feats = {
        "passthrough_ratio_24h": round(ratio_24h, 4),
        "passthrough_ratio_7d": round(ratio_7d, 4),
        "passthrough_baseline_zscore": round(baseline_zscore, 4),
        "is_cold_start": is_cold_start,
        "has_device_telemetry": 1.0 if has_dev else 0.0,
        "has_ip_telemetry": 1.0 if has_ip else 0.0,
        "has_location_telemetry": 1.0 if has_loc else 0.0,
        "has_balance_telemetry": 1.0 if has_bal else 0.0,
        "has_channel_telemetry": 1.0 if has_chan else 0.0,
        "balance_drain_ratio_max": round(drain_max, 4),
        "balance_drain_high_count": float(drain_high_cnt),
        "is_new_device": is_new_dev,
        "channel_switch_1h_count": float(chan_switch_1h),
        "geo_max_implied_kmh": round(max_kmh, 2),
        "geo_impossible_hops": float(geo_hops),
        "geo_unresolved_location_flag": float(geo_unresolved),
        "shared_ip_accounts_1h": float(shared_ip_accs),
        "shared_ip_distinct_devices_1h": float(shared_ip_devs),
        "ip_to_device_cardinality_ratio": ip_to_dev_ratio,
        "ip_turnover_24h": ip_turn_24h,
        "device_turnover_24h": dev_turn_24h,
        "probe_then_spike_ratio": probe_ratio,
        "micro_probe_spike_count": float(probe_spikes),
        "micro_tx_count_24h": micro_tx_cnt_24h,
    }

    # 7. Optional JA3 TLS Fingerprint Signals (strictly weak-to-moderate; gated behind enable_ja3_signal)
    ja3_signals: dict[str, Any] = {
        "enabled": bool(c.enable_ja3_signal),
        "shared_ja3_accounts": 0,
        "shared_ja3_token": "",
        "known_automation": False,
        "automation_label": "",
        "automation_ja3_token": "",
        "distinct_ja3_in_window": 0,
        "ja3_rotation": False,
        "flags": [],
    }
    if c.enable_ja3_signal and not acc_txs.empty and "ja3_hash" in acc_txs.columns:
        auto_map, browser_allowlist = load_ja3_catalog(c.ja3_config_path or None)
        s_ja3_cnt, s_ja3_tok = shared_ja3_stats if shared_ja3_stats else (0, "")
        if s_ja3_cnt >= c.ja3_shared_min_accounts:
            ja3_signals["shared_ja3_accounts"] = int(s_ja3_cnt)
            ja3_signals["shared_ja3_token"] = s_ja3_tok
            ja3_signals["flags"].append("SHARED_JA3_ACCOUNTS")

        # Outbound requests carry the account owner's client TLS fingerprint
        out_ja3_rows = send_rows if not send_rows.empty else acc_txs
        out_ja3_vals = [
            v
            for v in out_ja3_rows["ja3_hash"].map(normalize_valid_ja3).tolist()
            if v
        ]
        for h_val in out_ja3_vals:
            if h_val not in browser_allowlist and h_val in auto_map:
                ja3_signals["known_automation"] = True
                ja3_signals["automation_label"] = auto_map[h_val]
                ja3_signals["automation_ja3_token"] = mask_ja3_for_log(h_val)
                if "JA3_KNOWN_AUTOMATION" not in ja3_signals["flags"]:
                    ja3_signals["flags"].append("JA3_KNOWN_AUTOMATION")
                break

        rot_win = float(max(1.0, c.ja3_rotation_window_sec))
        rot_ts = _series_to_epoch_sec(out_ja3_rows["ts"]).astype(np.float64)
        rot_mask = rot_ts >= (ref_sec - rot_win)
        rot_hashes = {
            v
            for v in out_ja3_rows.loc[rot_mask, "ja3_hash"].map(normalize_valid_ja3).tolist()
            if v
        }
        ja3_signals["distinct_ja3_in_window"] = len(rot_hashes)
        if len(rot_hashes) >= c.ja3_rotation_min_distinct:
            ja3_signals["ja3_rotation"] = True
            ja3_signals["flags"].append("JA3_ROTATION")

    # Check if account saw a brand-new device alongside high drain / channel switch
    new_device_with_drain = bool(is_new_dev > 0.0 and drain_high_cnt > 0)

    return {
        "features": feats,
        "window_flows": {"sent_24h": s24, "recv_24h": r24, "sent_7d": s7d, "recv_7d": r7d},
        "new_device_with_drain": new_device_with_drain,
        "same_device_travel": same_device_travel,
        "ja3_signals": ja3_signals,
        "has_telemetry": {
            "device": has_dev,
            "ip": has_ip,
            "location": has_loc,
            "balance": has_bal,
            "channel": has_chan,
        },
    }
