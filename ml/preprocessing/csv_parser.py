"""
AEGIS - Enterprise Robust CSV Parser
Handles:
- Header vs Data Row column-count discrepancies
- Prevents Pandas from silently treating column 0 as an unnamed index column (R-style index)
- Semantic alignment of header tokens to data columns when headers are missing/shifted
- Safe byte-stream, string buffer, and file-path ingestion
- Memory-efficient streaming peek for lightweight pre-validation
"""
from __future__ import annotations
import csv
import io
import re
from collections.abc import Callable, Iterator
from typing import Any, Optional
import pandas as pd


def is_country_code(val: str) -> bool:
    """Check if value looks like a 2-letter ISO country code (e.g. IN, US, GB)."""
    s = val.strip()
    return len(s) == 2 and s.isupper() and s.isalpha()


def is_channel_token(val: str) -> bool:
    """Check if value is a known or plausible payment channel identifier."""
    known_channels = {
        "UPI", "ATM", "NET_BANKING", "CARD", "ONLINE_NETBANKING",
        "MOBILE", "WEB", "BRANCH", "POS", "TRANSFER", "CHECK", "DEBIT", "CREDIT"
    }
    return val.strip().upper() in known_channels


def is_numeric_token(val: str) -> bool:
    """Check if value can be parsed as a float."""
    try:
        float(val.strip())
        return True
    except (ValueError, AttributeError):
        return False


def is_datetime_token(val: str) -> bool:
    """Check if value matches ISO-like date/time."""
    s = val.strip()
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}", s))


def align_csv_headers(header_tokens: list[str], sample_rows: list[list[str]]) -> list[str]:
    """
    Given header tokens from CSV line 1 and sample data rows, resolve the true column names
    when row column count does not match header column count.
    """
    if not sample_rows:
        return list(header_tokens)

    # Filter out empty sample rows
    valid_samples = [r for r in sample_rows if r and len(r) > 0]
    if not valid_samples:
        return list(header_tokens)

    header_len = len(header_tokens)
    row_lens = [len(r) for r in valid_samples]
    # Dominant row length
    row_len = max(set(row_lens), key=row_lens.count)

    if header_len == row_len:
        return list(header_tokens)

    # Check if column 0 is an unnamed sequential index (0, 1, 2... or 1, 2, 3...)
    col0_vals = [r[0].strip() for r in valid_samples if len(r) > 0]
    is_col0_index = False
    try:
        nums = [int(v) for v in col0_vals]
        if nums == list(range(nums[0], nums[0] + len(nums))):
            is_col0_index = True
    except (ValueError, TypeError):
        pass

    if is_col0_index and row_len == header_len + 1:
        return ["_row_index"] + list(header_tokens)

    # Case: Row length > Header length (e.g. 15 data values vs 14 headers)
    # Trace semantic correspondence between data values and expected headers
    aligned_headers: list[str] = []
    h_idx = 0

    for col_idx in range(row_len):
        col_vals = [r[col_idx].strip() for r in valid_samples if len(r) > col_idx and r[col_idx].strip()]

        if h_idx < header_len:
            h_name = header_tokens[h_idx]

            # Scenario A: 'channel' is expected next, but column contains ISO country codes (e.g. 'IN')
            # and next column contains actual payment channel (e.g. 'UPI')
            if h_name == "channel" and col_vals and all(is_country_code(v) for v in col_vals):
                aligned_headers.append("country")
                continue

            # Scenario B: 'account_balance' is expected next, but column contains payment channel strings
            # and the subsequent column contains numeric balance
            if h_name == "account_balance" and col_vals and all(is_channel_token(v) for v in col_vals):
                aligned_headers.append("channel")
                continue

            aligned_headers.append(h_name)
            h_idx += 1
        else:
            # Trailing extra data column without header
            aligned_headers.append(f"unnamed_column_{col_idx}")

    return aligned_headers


def robust_read_csv(
    source: bytes | bytearray | io.IOBase | str,
    nrows: Optional[int] = None,
    dtype: Any = None,
) -> pd.DataFrame:
    """
    Enterprise-grade CSV loader that safely parses transaction files into DataFrames.
    Guarantees:
    - Never converts column 0 into a DataFrame index (enforces index_col=False)
    - Detects and aligns mismatched header tokens with data rows
    - Preserves all transaction rows and columns without silent column-shifting
    """
    if isinstance(source, (bytes, bytearray)):
        stream: io.IOBase = io.BytesIO(source)
    elif isinstance(source, str) and not source.startswith(("http://", "https://")) and "\n" not in source:
        with open(source, "rb") as stream:
            return _read_csv(stream, nrows=nrows, dtype=dtype)
    elif isinstance(source, str):
        stream = io.BytesIO(source.encode("utf-8"))
    else:
        stream = source

    return _read_csv(stream, nrows=nrows, dtype=dtype)


def iter_csv_chunks(
    path: str, chunksize: int, on_read: Callable[[int], None] | None = None
) -> Iterator[pd.DataFrame]:
    with open(path, "rb") as stream:
        reader = _read_csv(stream, chunksize=chunksize, dtype=str)
        if isinstance(reader, pd.DataFrame):
            yield reader
        else:
            with reader:
                for chunk in reader:
                    if on_read is not None:
                        on_read(stream.tell())
                    yield chunk


def _read_csv(stream: io.IOBase, **options: Any):
    stream.seek(0)

    # Use TextIOWrapper to inspect first lines
    text_stream = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
    reader = csv.reader(text_stream)
    try:
        header_row = next(reader)
    except StopIteration:
        text_stream.detach()
        return pd.DataFrame()

    sample_rows = []
    for _ in range(50):
        try:
            r = next(reader)
            if r:
                sample_rows.append(r)
        except StopIteration:
            break

    # Detach wrapper so the underlying stream is preserved
    text_stream.detach()
    if hasattr(stream, "seek"):
        stream.seek(0)

    if options.get("chunksize") and sample_rows:
        # Wide rows need smaller chunks even when the row limit is unchanged.
        sample_width = max(sum(len(cell.encode("utf-8")) + 1 for cell in row) for row in sample_rows)
        options["chunksize"] = min(options["chunksize"], max(1, (8 * 1024 * 1024) // sample_width))

    if not sample_rows:
        return pd.read_csv(stream, index_col=False, **options)

    header_tokens = [col.strip() for col in header_row]
    valid_samples = [r for r in sample_rows if r and len(r) > 0]
    if not valid_samples:
        return pd.read_csv(stream, index_col=False, **options)

    header_len = len(header_tokens)
    row_lens = [len(r) for r in valid_samples]
    dominant_row_len = max(set(row_lens), key=row_lens.count)

    if header_len == dominant_row_len:
        # Standard 1:1 matching
        return pd.read_csv(stream, index_col=False, **options)

    # Mismatched lengths: compute aligned headers
    resolved_headers = align_csv_headers(header_tokens, valid_samples)
    df = pd.read_csv(
        stream,
        skiprows=1,
        names=resolved_headers,
        index_col=False,
        **options,
    )
    return df


_FORMULA_PREFIX_RE = re.compile(r"^[=+\-@\t\r]")

# Text/identifier columns that can appear in CSV exports. Numeric columns such as
# ``amount`` and ``account_balance`` are deliberately excluded: prefixing ``-500``
# with an apostrophe would break numeric validation.
CSV_TEXT_COLUMNS: tuple[str, ...] = (
    "transaction_id",
    "sender_account_id",
    "receiver_account_id",
    "merchant_id",
    "beneficiary_id",
    "device_id",
    "ip_address",
    "location",
    "country",
    "source_country",
    "destination_country",
    "ja3_hash",
    "channel",
    "currency",
    "transaction_type",
)


def sanitize_csv_cell(value: Any, *, quote: bool = False) -> str:
    """Neutralize spreadsheet formula-injection prefixes (`=`, `+`, `-`, `@`, `\\t`, `\\r`).

    Matches ``apps/web/src/lib/sanitize.ts`` (`sanitizeCsvCell`) so CSV exports or
    rendered summaries cannot trigger Excel/Calc formula execution (e.g. `=cmd|'/C calc'!A0`).
    Leading whitespace is ignored when detecting the prefix, so ``" =1+1"`` is
    neutralized as well.
    """
    if value is None:
        raw = ""
    else:
        try:
            raw = "" if pd.isna(value) else str(value)
        except Exception:
            raw = str(value)
    safe = f"'{raw}" if _FORMULA_PREFIX_RE.match(raw.lstrip()) else raw
    if quote:
        escaped = safe.replace('"', '""')
        return f'"{escaped}"'
    return safe

