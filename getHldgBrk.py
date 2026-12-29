import hashlib
import json
import math
import calendar
from datetime import date, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd
import streamlit as st

from kite_auth import get_secret_value


HOLDINGS_TABLE_NAME = "holdings_breakdown"
INDICES_TABLE_NAME = "Indices_constituents"
EXITED_HOLDINGS_INDEX_NAME = "Exited Holdings"
HOLDINGS_BREAKDOWN_DF_STATE_KEY = "holdings_breakdown_df"
HOLDINGS_BREAKDOWN_VIEW_STATE_KEY = "holdings_breakdown_view_enabled"
HOLDINGS_COLUMN_MAP = {
    "Row Type": "row_type",
    "Symbol": "symbol",
    "Sector": "sector",    
    "ISIN": "isin",
    "Total Qty": "total_qty",
    "Buy Avg": "buy_avg",
    "Invested": "invested",
    "LTP": "ltp",
    "Present": "present_value",
    "P&L": "pnl",
    "P&L %": "pnl_pct",
    "P&L chg": "pnl_pct",
    "Date": "trade_date",
    "Trade Type": "trade_type",
    "Batch Qty": "batch_qty",
    "Batch Price": "batch_price",
    "Age(Days)": "age_days",
    "Batch P&L": "batch_pnl",
    "Batch P&L %": "batch_pnl_pct",
    "Present Age": "present_age",
}
REQUIRED_HOLDINGS_COLUMNS = {"Row Type", "Symbol"}
NUMERIC_HOLDINGS_COLUMNS = [    
    "buy_avg",
    "invested",
    "ltp",
    "exit_price",
    "present_value",
    "pnl",    
    "pnl_pct",
    "batch_price",
    "batch_pnl",
    "batch_pnl_pct",
]
INTEGER_HOLDINGS_COLUMNS = ["total_qty","age_days","batch_qty", "exit_qty"]
SUPABASE_EXCLUDED_WRITE_COLUMNS = {
    "id",
    "created_at",
    "updated_at",
    "pnl_pct",
    "batch_pnl",
    "batch_pnl_pct",
    "present_age",
}
ORDER_SOURCE_COLUMN = "source_order_ids"
ORDER_SYNC_SKIPPED_SELLS_STATE_KEY = "holdings_breakdown_skipped_sell_orders"
BREAKDOWN_SUGGESTION_COLUMN = "Suggestion"
BREAKDOWN_ORDER_QTY_COLUMN = "Order Qty"
BREAKDOWN_ORDER_TIMESTAMP_COLUMN = "Order Timestamp"
BREAKDOWN_BATCH_ID_COLUMN = "Batch ID"
BREAKDOWN_EDITOR_VISIBLE_KEY = "holdings_breakdown_editor_visible"
BREAKDOWN_EDITOR_MESSAGE_KEY = "holdings_breakdown_editor_message"
BREAKDOWN_EDITOR_RELOAD_KEY = "holdings_breakdown_editor_reload"
BREAKDOWN_EDITOR_ID_COLUMN = "_row_id"
BREAKDOWN_EDITOR_FIELDS = {
    "Symbol": ("symbol", "code"),
    "Sector": ("sector", "text"),
    "ISIN": ("isin", "code"),
    "Date": ("trade_date", "date"),
    "Trade Type": ("trade_type", "code"),
    "Total Qty": ("total_qty", "integer"),
    "Buy Avg": ("buy_avg", "number"),
    "Batch Qty": ("batch_qty", "integer"),
    "Batch Price": ("batch_price", "number"),
    "Status": ("holding_status", "status"),
    "Exit Date": ("exit_date", "date"),
    "Exit Qty": ("exit_qty", "integer"),
    "Exit Price": ("exit_price", "number"),
    "Source Order IDs": (ORDER_SOURCE_COLUMN, "text"),
}
BREAKDOWN_EDITOR_CALCULATED_COLUMNS = ["Invested", "LTP", "Present", "P&L", "P&L %", "Age"]
BREAKDOWN_EDITOR_EDITS_KEY = "holdings_breakdown_editor_edits"
BREAKDOWN_EDITOR_ACTION_KEY = "holdings_breakdown_editor_action"
BREAKDOWN_EDITOR_SUMMARY_COLUMNS = [
    "Total Qty", "Buy Avg", "Invested", "Present", "LTP", "P&L", "P&L %", "Status", "Trade Type",
    "Date", "Exit Date", "Exit Qty", "Exit Price", "Symbol", "Sector", "ISIN", "Age",
]
BREAKDOWN_EDITOR_BATCH_COLUMNS = [
    "Date", "Batch Qty", "Batch Price", "Trade Type", "Status", "Exit Date", "Exit Qty",
    "Exit Price", "Invested", "Present", "LTP", "P&L", "P&L %", "Age", "Symbol", "Sector", "ISIN",
    "Source Order IDs",
]
BREAKDOWN_EDITOR_LAYOUT = [8, 1.1]
BREAKDOWN_EDITOR_PAGE_SIZE = 10
BREAKDOWN_EDITOR_ROW_HEIGHT = 46
# Only delivery and margin-funded equity orders become holdings.
HOLDING_ORDER_PRODUCTS = {"CNC", "MTF"}
TODAY_ORDERS_STATE_KEY = "kite_today_orders"
HELD_STATUS = "Hldg"
DEFAULT_TRADE_TYPE = "CNC"
HOLDING_ORDER_EXCHANGES = {"NSE", "BSE"}

def _json_safe_value(value: Any) -> Any:
    """Convert pandas/numpy values into JSON-safe primitives for Supabase."""
    if pd.isna(value):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _chunk_records(records: list[dict[str, Any]], chunk_size: int) -> list[list[dict[str, Any]]]:
    return [records[i : i + chunk_size] for i in range(0, len(records), chunk_size)]


def _get_supabase_holdings_config() -> tuple[str, str, str]:
    supabase_url = get_secret_value("SUPABASE_URL").strip().rstrip("/")
    supabase_key = get_secret_value("SUPABASE_SERVICE_ROLE_KEY").strip()
    table_name = get_secret_value("SUPABASE_HOLDINGS_TABLE_NAME").strip() or HOLDINGS_TABLE_NAME

    if not supabase_url or not supabase_key:
        raise ValueError(
            "Missing Supabase config. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY "
            "in .streamlit/secrets.toml or environment variables."
        )

    return supabase_url, supabase_key, table_name


def _supabase_headers(supabase_key: str, *, write: bool = False) -> dict[str, str]:
    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
    }
    if write:
        headers["Content-Type"] = "application/json"
        headers["Prefer"] = "return=minimal"
    return headers


def _get_supabase_indices_config() -> tuple[str, str, str]:
    supabase_url = get_secret_value("SUPABASE_URL").strip().rstrip("/")
    supabase_key = get_secret_value("SUPABASE_SERVICE_ROLE_KEY").strip()
    table_name = get_secret_value("SUPABASE_INDICES_TABLE_NAME").strip() or INDICES_TABLE_NAME

    if not supabase_url or not supabase_key:
        raise ValueError(
            "Missing Supabase config. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY "
            "in .streamlit/secrets.toml or environment variables."
        )

    return supabase_url, supabase_key, table_name


def sync_exited_holdings_index() -> int:
    """Merge exited symbols into the single `Exited Holdings` index row."""
    supabase_url, supabase_key, table_name = _get_supabase_indices_config()
    encoded_table_name = quote(table_name, safe="")
    index_filter = quote(EXITED_HOLDINGS_INDEX_NAME, safe="")
    endpoint = (
        f"{supabase_url}/rest/v1/{encoded_table_name}"
        f"?select=Index,Constituents&Index=eq.{index_filter}"
    )
    request = Request(endpoint, headers=_supabase_headers(supabase_key), method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            existing_records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Supabase exited holdings index lookup failed - HTTP {exc.code}: {body or exc.reason}") from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase exited holdings index lookup failed: {exc.reason}") from exc

    existing_symbols = {
        symbol.strip().upper()
        for record in existing_records
        for symbol in str(record.get("Constituents") or "").split(",")
        if symbol.strip()
    }
    exited_holdings_df = load_exited_holdings_breakdown_from_supabase()
    if exited_holdings_df.empty or not {"symbol", "row_type", "total_qty"}.issubset(
        exited_holdings_df.columns
    ):
        historical_symbols = set()
    else:
        row_type = exited_holdings_df["row_type"].astype(str).str.upper().str.strip()
        status = exited_holdings_df.get(
            "holding_status", pd.Series(index=exited_holdings_df.index, dtype=object)
        ).apply(_is_exited_status)
        total_qty = pd.to_numeric(exited_holdings_df["total_qty"], errors="coerce")
        historical_symbols = {
            _normalized_symbol_value(symbol)
            for symbol in exited_holdings_df.loc[
                row_type.eq("SUMMARY") & status & total_qty.le(0),
                "symbol",
            ]
            if _normalized_symbol_value(symbol)
        }
    all_symbols = sorted(existing_symbols | historical_symbols)
    if not all_symbols:
        return 0

    payload = json.dumps(
        {"Index": EXITED_HOLDINGS_INDEX_NAME, "Constituents": ", ".join(all_symbols)}
        if existing_records
        else [{"Index": EXITED_HOLDINGS_INDEX_NAME, "Constituents": ", ".join(all_symbols)}]
    ).encode("utf-8")
    write_endpoint = endpoint if existing_records else f"{supabase_url}/rest/v1/{encoded_table_name}"
    request = Request(
        write_endpoint,
        data=payload,
        headers=_supabase_headers(supabase_key, write=True),
        method="PATCH" if existing_records else "POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            response.read()
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Supabase exited holdings index write failed - HTTP {exc.code}: {body or exc.reason}") from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase exited holdings index write failed: {exc.reason}") from exc

    return len(all_symbols)


def _record_numeric_value(value: Any) -> float | None:
    value = _json_safe_value(value)
    if value is None:
        return None
    converted = pd.to_numeric(value, errors="coerce")
    if pd.isna(converted):
        return None
    return float(converted)


def _record_integer_value(value: Any) -> int | None:
    value = _record_numeric_value(value)
    if value is None:
        return None
    return int(value)


def _is_bonus_trade_type(value: Any) -> bool:
    return str(value or "").upper().strip() == "BONUS"


def _zero_price_requires_bonus(batch_price: Any) -> bool:
    parsed_price = _record_numeric_value(batch_price)
    return parsed_price is not None and parsed_price <= 0


def _json_safe_record(record: dict[str, Any]) -> dict[str, Any]:
    safe_record = {key: _json_safe_value(value) for key, value in record.items()}
    for column in NUMERIC_HOLDINGS_COLUMNS:
        if column in safe_record:
            safe_record[column] = _record_numeric_value(safe_record[column])
    for column in INTEGER_HOLDINGS_COLUMNS:
        if column in safe_record:
            safe_record[column] = _record_integer_value(safe_record[column])
    return safe_record

def _source_order_quantities(value: Any) -> dict[str, int | None]:
    """Parse "order_id" and "order_id:sold_qty" entries, oldest first."""
    quantities: dict[str, int | None] = {}
    for entry in str(_json_safe_value(value) or "").split(","):
        order_id, _, quantity = entry.strip().partition(":")
        if order_id:
            quantities[order_id] = int(quantity) if quantity.isdigit() else None
    return quantities


def _source_order_ids(value: Any) -> set[str]:
    return set(_source_order_quantities(value))


def _with_source_order_id(
    record: dict[str, Any],
    order_id: Any,
    sold_quantity: int | None = None,
) -> dict[str, Any]:
    """Add an order to a batch; sells also record how many shares they took from it."""
    quantities = _source_order_quantities(record.get(ORDER_SOURCE_COLUMN))
    normalized_order_id = str(order_id or "").strip()
    if normalized_order_id:
        previous_quantity = quantities.pop(normalized_order_id, None)
        quantities[normalized_order_id] = (
            (previous_quantity or 0) + sold_quantity
            if sold_quantity is not None
            else previous_quantity
        )
    if quantities:
        record[ORDER_SOURCE_COLUMN] = ",".join(
            source_id if quantity is None else f"{source_id}:{quantity}"
            for source_id, quantity in quantities.items()
        )
    return record


def _supabase_write_record(record: dict[str, Any]) -> dict[str, Any]:
    safe_record = _json_safe_record(record)
    return {
        key: value
        for key, value in safe_record.items()
        if key not in SUPABASE_EXCLUDED_WRITE_COLUMNS
    }


def _holdings_upload_patch(
    existing_record: dict[str, Any],
    uploaded_record: dict[str, Any],
    update_columns: set[str] | None = None,
) -> dict[str, Any]:
    """Return the uploaded values that differ; blank cells never erase saved values."""
    existing_safe = _supabase_write_record(existing_record)
    uploaded_safe = _supabase_write_record(uploaded_record)
    if "trade_type" in uploaded_safe:
        uploaded_safe["trade_type"] = _trade_type(uploaded_safe["trade_type"]) or None
    if update_columns is not None:
        uploaded_safe = _filter_record_columns(uploaded_safe, update_columns)
    return {
        key: value
        for key, value in uploaded_safe.items()
        if value is not None and existing_safe.get(key) != value
    }


def _mapped_holdings_upload_columns(df: pd.DataFrame) -> set[str]:
    mapped_columns: set[str] = set()
    for column in df.columns.astype(str).str.strip():
        if column.startswith("Unnamed"):
            continue
        mapped_column = HOLDINGS_COLUMN_MAP.get(column)
        if mapped_column is not None:
            mapped_columns.add(mapped_column)
    return mapped_columns


def _filter_record_columns(record: dict[str, Any], columns: set[str]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key in columns}


def _read_holdings_breakdown_upload(uploaded_file) -> pd.DataFrame:
    filename = uploaded_file.name.lower()
    if filename.endswith(".csv"):
        return pd.read_csv(uploaded_file)
    if filename.endswith(".xlsx"):
        return pd.read_excel(uploaded_file)
    raise ValueError("Upload a CSV or XLSX file.")


def _normalize_trade_date(value: Any) -> Any:
    if pd.isna(value) or value == "":
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return _json_safe_value(value)
    if isinstance(value, (int, float)) and math.isfinite(value):
        return (pd.Timestamp("1899-12-30") + pd.to_timedelta(int(value), unit="D")).date().isoformat()

    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date().isoformat()


def _is_exited_status(value: Any) -> bool:
    return str(value or "").strip().upper() == "EXITED"


def _is_partial_exit(row: Any) -> bool:
    """Check for a batch sold only in part: it stays held and keeps its exit details."""
    exit_qty = _record_numeric_value(row.get("exit_qty"))
    return bool(exit_qty) and exit_qty != _record_numeric_value(row.get("batch_qty"))


def _held_status(value: Any) -> str:
    """Return the status of shares still held: the user's own text, or Hldg."""
    text = str(_json_safe_value(value) or "").strip()
    is_usual = text.upper() in {"", "EXITED", HELD_STATUS.upper()}
    return HELD_STATUS if is_usual else text


def _trade_type(value: Any) -> str:
    """Return a trade type in capitals, or blank."""
    return str(_json_safe_value(value) or "").upper().strip()


def _is_option_row(row: Any) -> bool:
    return str(_json_safe_value(row.get("sector")) or "").upper().strip() == "OPTIONS"


def _with_breakdown_defaults(record: dict[str, Any]) -> dict[str, Any]:
    """Give a new row its trade type and status."""
    record = dict(record)
    if not _is_exited_status(record.get("holding_status")):
        record["holding_status"] = _held_status(record.get("holding_status"))
    record["trade_type"] = _trade_type(record.get("trade_type")) or (
        None if _is_option_row(record) else DEFAULT_TRADE_TYPE
    )
    return record


def write_breakdown_rows(
    ltp_by_symbol: dict[str, float],
    *,
    inserts: list[dict[str, Any]] | None = None,
    updates: dict[Any, dict[str, Any]] | None = None,
    deletes: list[Any] | None = None,
    recalculate: set[str] | None = None,
    before_df: pd.DataFrame | None = None,
) -> set[str]:
    """Save breakdown changes; every form, order and upload goes through here.

    Batches are written first, then each stock's summaries are calculated from them. before_df
    has the stocks' rows before this change, and is loaded when the caller doesn't have it.
    Returns the stocks that no longer hold any shares.
    """
    if recalculate and before_df is None:
        before_df = load_holdings_breakdown_for_symbols(sorted(recalculate))
    for record in inserts or []:
        insert_holdings_breakdown_row(_with_breakdown_defaults(record))
    for row_id, record in (updates or {}).items():
        update_holdings_breakdown_row(row_id, record)
    for row_id in deletes or []:
        delete_holdings_breakdown_row(row_id)
    return {
        symbol
        for symbol in sorted(recalculate or set())
        if _recalculate_or_create_holdings_summary(symbol, ltp_by_symbol, before_df) == 0
    }


def _parse_trade_date(value: Any) -> date | None:
    if value is None:
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _holding_age_days(trade_date: Any) -> int | None:
    parsed_trade_date = _parse_trade_date(trade_date)
    if parsed_trade_date is None:
        return None
    return max((date.today() - parsed_trade_date).days, 0)


def _holding_present_age(trade_date: Any) -> str | None:
    parsed_trade_date = _parse_trade_date(trade_date)
    if parsed_trade_date is None:
        return None

    today = date.today()
    if parsed_trade_date > today:
        return "0 Yr 0 M 0 D"

    years = today.year - parsed_trade_date.year
    months = today.month - parsed_trade_date.month
    days = today.day - parsed_trade_date.day

    if days < 0:
        months -= 1
        previous_month = today.month - 1 or 12
        previous_month_year = today.year if today.month > 1 else today.year - 1
        days += calendar.monthrange(previous_month_year, previous_month)[1]

    if months < 0:
        years -= 1
        months += 12

    return f"{years} Yr {months} M {days} D"


def clean_holdings_breakdown_for_supabase(df: pd.DataFrame) -> pd.DataFrame:
        
    #strips column names
    #removes blank rows and Unnamed columns
    df = df.copy()
    df.columns = df.columns.astype(str).str.strip()
    df = df.dropna(how="all")
    df = df.loc[:, ~df.columns.astype(str).str.startswith("Unnamed")]
    
    #validates required columns: Row Type, Symbol
    missing_columns = REQUIRED_HOLDINGS_COLUMNS - set(df.columns)
    if missing_columns:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing_columns))}")
    
    #renames columns using HOLDINGS_COLUMN_MAP and removes duplicates by preferring the first occurrence
    df = df.rename(columns=HOLDINGS_COLUMN_MAP)
    if df.columns.duplicated().any():
        deduplicated_df = pd.DataFrame(index=df.index)
        for column in dict.fromkeys(df.columns):
            same_name_columns = df.loc[:, df.columns == column]
            if same_name_columns.shape[1] == 1:
                deduplicated_df[column] = same_name_columns.iloc[:, 0]
            else:
                deduplicated_df[column] = same_name_columns.bfill(axis=1).iloc[:, 0]
        df = deduplicated_df

    expected_columns = list(dict.fromkeys(HOLDINGS_COLUMN_MAP.values()))
    df = df[[column for column in expected_columns if column in df.columns]]

    df = df[df["row_type"].notna() & df["symbol"].notna()]
    if df.empty:
        raise ValueError("No holdings rows found after removing blank rows.")

    if "sector" in df.columns:
        symbol_key = _normalized_symbol_series(df["symbol"])
        df["sector"] = df["sector"].apply(_json_safe_value)
        summary_rows = df["row_type"].astype(str).str.upper().str.strip().eq("SUMMARY")
        sector_by_symbol = (
            df.loc[summary_rows]
            .assign(symbol_key=symbol_key[summary_rows])
            .dropna(subset=["sector"])
            .drop_duplicates("symbol_key")
            .set_index("symbol_key")["sector"]
            .to_dict()
        )
        df["sector"] = df["sector"].where(df["sector"].notna(), symbol_key.map(sector_by_symbol))


    #converts numeric/integer columns
    for column in NUMERIC_HOLDINGS_COLUMNS:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    for column in INTEGER_HOLDINGS_COLUMNS:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce").apply(
                lambda value: int(value) if pd.notna(value) else None
            )

    #normalizes trade_date #computes age_days and present_age
    if "trade_date" in df.columns:
        df["trade_date"] = df["trade_date"].apply(_normalize_trade_date)
        df["age_days"] = df["trade_date"].apply(_holding_age_days)
        df["present_age"] = df["trade_date"].apply(_holding_present_age)
    else:
        df["age_days"] = None
        df["present_age"] = None

    #JSON-cleans values
    for column in df.columns:
        df[column] = df[column].apply(_json_safe_value)

    return df


def _normalized_symbol_series(series: pd.Series) -> pd.Series:
    return series.astype(str).str.upper().str.strip()


def _normalized_symbol_value(symbol: Any) -> str:
    if isinstance(symbol, float) and math.isnan(symbol):
        return ""  # A blank value, not a symbol or ISIN called "NAN".
    return str(symbol or "").upper().strip()


def _ltp_match_symbol(symbol: Any) -> str:
    normalized_symbol = _normalized_symbol_value(symbol)
    for suffix in ("-RR", "-IV"):
        if normalized_symbol.endswith(suffix):
            return normalized_symbol.removesuffix(suffix)
    return normalized_symbol


def _ltp_lookup_maps(ltp_by_symbol: dict[str, float]) -> tuple[dict[str, float], dict[str, float]]:
    exact_ltp_by_symbol: dict[str, float] = {}
    fallback_ltp_by_symbol: dict[str, float] = {}
    for symbol, ltp in (ltp_by_symbol or {}).items():
        if symbol is None or pd.isna(ltp):
            continue
        exact_key = _normalized_symbol_value(symbol)
        fallback_key = _ltp_match_symbol(symbol)
        if exact_key:
            exact_ltp_by_symbol[exact_key] = ltp
        if fallback_key and fallback_key not in fallback_ltp_by_symbol:
            fallback_ltp_by_symbol[fallback_key] = ltp
    return exact_ltp_by_symbol, fallback_ltp_by_symbol


def _lookup_ltp(ltp_by_symbol: dict[str, float], symbol: Any, default: Any = None) -> Any:
    exact_ltp_by_symbol, fallback_ltp_by_symbol = _ltp_lookup_maps(ltp_by_symbol)
    symbol_key = _normalized_symbol_value(symbol)
    if symbol_key in exact_ltp_by_symbol:
        return exact_ltp_by_symbol[symbol_key]
    return fallback_ltp_by_symbol.get(_ltp_match_symbol(symbol), default)


def enrich_holdings_breakdown_with_ltp(
    df: pd.DataFrame, ltp_by_symbol: dict[str, float]
) -> tuple[pd.DataFrame, list[str]]:
    
    #maps live LTP by symbol
    df = df.copy()
    if "symbol" not in df.columns:
        return df, []

    normalized_ltp_by_symbol, fallback_ltp_by_symbol = _ltp_lookup_maps(ltp_by_symbol)
    symbol_key = _normalized_symbol_series(df["symbol"])
    live_ltp = pd.to_numeric(symbol_key.map(normalized_ltp_by_symbol), errors="coerce")
    fallback_symbol_key = symbol_key.apply(_ltp_match_symbol)
    fallback_live_ltp = pd.to_numeric(fallback_symbol_key.map(fallback_ltp_by_symbol), errors="coerce")
    live_ltp = live_ltp.where(live_ltp.notna(), fallback_live_ltp)
    row_type = df["row_type"].astype(str).str.upper().str.strip()
    exited_rows = df.get("holding_status", pd.Series(index=df.index, dtype=object)).apply(_is_exited_status)
    active_rows = ~exited_rows
    matched_rows = live_ltp.notna() & active_rows

    if "ltp" not in df.columns:
        df["ltp"] = None
    df.loc[matched_rows, "ltp"] = live_ltp[matched_rows]

    summary_rows = matched_rows & row_type.eq("SUMMARY")
    batch_rows = matched_rows & row_type.eq("BATCH")
    exited_summary_rows = exited_rows & row_type.eq("SUMMARY")
    exited_batch_rows = exited_rows & row_type.eq("BATCH")

    #recalculates present_value, pnl, pnl_pct
    #recalculates batch-level batch_pnl, batch_pnl_pct
   
    for column in ["total_qty", "invested", "batch_qty", "exit_qty", "batch_price", "ltp", "exit_price"]:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    if "present_value" not in df.columns:
        df["present_value"] = float("nan")
    if "pnl" not in df.columns:
        df["pnl"] = float("nan")
    if "pnl_pct" not in df.columns:
        df["pnl_pct"] = float("nan")
    if "batch_pnl" not in df.columns:
        df["batch_pnl"] = float("nan")
    if "batch_pnl_pct" not in df.columns:
        df["batch_pnl_pct"] = float("nan")

    if {"total_qty", "ltp"}.issubset(df.columns):
        df.loc[summary_rows, "present_value"] = (
            df.loc[summary_rows, "total_qty"] * df.loc[summary_rows, "ltp"]
        )

    if {"present_value", "invested"}.issubset(df.columns):
        df.loc[summary_rows, "pnl"] = (
            df.loc[summary_rows, "present_value"] - df.loc[summary_rows, "invested"]
        )

    if {"pnl", "invested"}.issubset(df.columns):
        invested = df.loc[summary_rows, "invested"]
        df.loc[summary_rows, "pnl_pct"] = (
            df.loc[summary_rows, "pnl"].where(invested.ne(0)) / invested * 100
        )

    if {"batch_qty", "ltp"}.issubset(df.columns):
        df.loc[batch_rows, "present_value"] = (
            df.loc[batch_rows, "batch_qty"] * df.loc[batch_rows, "ltp"]
        )

    if {"batch_qty", "ltp", "batch_price"}.issubset(df.columns):
        df.loc[batch_rows, "batch_pnl"] = df.loc[batch_rows, "batch_qty"] * (
            df.loc[batch_rows, "ltp"] - df.loc[batch_rows, "batch_price"]
        )

    if {"ltp", "batch_price"}.issubset(df.columns):
        batch_price = df.loc[batch_rows, "batch_price"]
        df.loc[batch_rows, "batch_pnl_pct"] = (
            (df.loc[batch_rows, "ltp"] - batch_price).where(batch_price.ne(0))
            / batch_price
            * 100
        )

    if {"total_qty", "exit_price"}.issubset(df.columns):
        df.loc[exited_summary_rows, "present_value"] = (
            df.loc[exited_summary_rows, "total_qty"] * df.loc[exited_summary_rows, "exit_price"]
        )

    if {"present_value", "invested"}.issubset(df.columns):
        df.loc[exited_summary_rows, "pnl"] = (
            df.loc[exited_summary_rows, "present_value"] - df.loc[exited_summary_rows, "invested"]
        )

    if {"pnl", "invested"}.issubset(df.columns):
        invested = df.loc[exited_summary_rows, "invested"]
        df.loc[exited_summary_rows, "pnl_pct"] = (
            df.loc[exited_summary_rows, "pnl"].where(invested.ne(0)) / invested * 100
        )

    #handles exited rows differently using exit_price instead of live LTP, 
    #and also adjusts batch-level quantities and P&L based on exit_qty if available
    exited_qty = (
        pd.to_numeric(df.loc[exited_batch_rows, "exit_qty"], errors="coerce")
        if "exit_qty" in df.columns
        else pd.Series(index=df.loc[exited_batch_rows].index, dtype=float)
    )
    exited_qty = exited_qty.fillna(pd.to_numeric(df.loc[exited_batch_rows, "batch_qty"], errors="coerce"))
    df["_exited_summary_qty"] = 0
    df.loc[exited_batch_rows, "_exited_summary_qty"] = exited_qty

    if {"batch_qty", "exit_price"}.issubset(df.columns):
        df.loc[exited_batch_rows, "present_value"] = (
            exited_qty * df.loc[exited_batch_rows, "exit_price"]
        )

    if {"batch_qty", "exit_price", "batch_price"}.issubset(df.columns):
        df.loc[exited_batch_rows, "batch_pnl"] = exited_qty * (
            df.loc[exited_batch_rows, "exit_price"] - df.loc[exited_batch_rows, "batch_price"]
        )

    if {"exit_price", "batch_price"}.issubset(df.columns):
        batch_price = df.loc[exited_batch_rows, "batch_price"]
        df.loc[exited_batch_rows, "batch_pnl_pct"] = (
            (df.loc[exited_batch_rows, "exit_price"] - batch_price).where(batch_price.ne(0))
            / batch_price
            * 100
        )

    if {"batch_qty", "exit_qty"}.issubset(df.columns):
        remaining_qty = (
            pd.to_numeric(df.loc[exited_batch_rows, "batch_qty"], errors="coerce").fillna(0)
            - exited_qty.fillna(0)
        ).clip(lower=0)
        partially_exited_rows = exited_batch_rows & remaining_qty.gt(0).reindex(df.index, fill_value=False)
        df.loc[partially_exited_rows, "batch_qty"] = remaining_qty.reindex(df.index)[partially_exited_rows]
        df.loc[partially_exited_rows, "holding_status"] = None
        partial_matched_rows = partially_exited_rows & live_ltp.notna()
        df.loc[partial_matched_rows, "ltp"] = live_ltp[partial_matched_rows]
        if {"batch_qty", "ltp"}.issubset(df.columns):
            df.loc[partial_matched_rows, "present_value"] = (
                df.loc[partial_matched_rows, "batch_qty"] * df.loc[partial_matched_rows, "ltp"]
            )
        if {"batch_qty", "ltp", "batch_price"}.issubset(df.columns):
            df.loc[partial_matched_rows, "batch_pnl"] = df.loc[partial_matched_rows, "batch_qty"] * (
                df.loc[partial_matched_rows, "ltp"] - df.loc[partial_matched_rows, "batch_price"]
            )
        if {"ltp", "batch_price"}.issubset(df.columns):
            batch_price = df.loc[partial_matched_rows, "batch_price"]
            df.loc[partial_matched_rows, "batch_pnl_pct"] = (
                (df.loc[partial_matched_rows, "ltp"] - batch_price).where(batch_price.ne(0))
                / batch_price
                * 100
            )
        active_rows = active_rows | partially_exited_rows
        matched_rows = matched_rows | partial_matched_rows

    if "total_qty" in df.columns:
        df.loc[exited_summary_rows, "total_qty"] = 0

    unmatched_symbols = (
        sorted(symbol_key[active_rows & ~matched_rows].dropna().unique().tolist())
        if normalized_ltp_by_symbol
        else []
    )
    return df, unmatched_symbols

def _format_display_value(value: Any, decimals: int = 2) -> str:
    if value is None or pd.isna(value):
        return "-"
    if isinstance(value, (int, float)):
        return f"{value:,.{decimals}f}"
    return str(value)


def _format_percent_value(value: Any, decimals: int = 2) -> str:
    formatted_value = _format_display_value(value, decimals)
    if formatted_value == "-":
        return formatted_value
    return f"{formatted_value}%"


def _pnl_color(value: Any) -> str:
    converted = pd.to_numeric(value, errors="coerce")
    if pd.isna(converted):
        return "#475569"
    if converted > 0:
        return "#047857"
    if converted < 0:
        return "#b91c1c"
    return "#475569"


def _style_pnl_columns(df: pd.DataFrame):
    pnl_columns = [
        column
        for column in ["batch_pnl", "batch_pnl_pct", "pnl", "pnl_pct", "Batch P&L", "Batch P&L %", "P&L", "P&L %","DayChg %"]
        if column in df.columns
    ]
    formatters = {
        column: _format_display_value
        for column in df.columns
        if column not in {"batch_pnl_pct", "pnl_pct", "Batch P&L %", "P&L %"}
    }
    for column in ["batch_pnl_pct", "pnl_pct", "Batch P&L %", "P&L %"]:
        if column in df.columns:
            formatters[column] = _format_percent_value

    styler = df.style.format(formatters, na_rep="-")
    for column in pnl_columns:
        styler = styler.map(lambda value: f"color: {_pnl_color(value)}; font-weight: 600", subset=[column])
    if "Trade Type" in df.columns:
        styler = styler.apply(
            lambda row: ["font-weight: 700"] * len(row)
            if str(row.get("Trade Type")).upper() == "TOTAL"
            else [""] * len(row),
            axis=1,
        )
    return styler


def _dataframe_height(row_count: int, *, min_rows: int = 1, max_rows: int | None = None) -> int:
    visible_rows = max(row_count, min_rows)
    if max_rows is not None:
        visible_rows = min(visible_rows, max_rows)
    header_height = 38
    row_height = 35
    border_padding = 4
    return header_height + (visible_rows + 1) * row_height + border_padding

def _summary_display_df(summary: pd.Series, *, show_metadata: bool = False) -> pd.DataFrame:
    row = {
        "Qty": summary.get("total_qty"),
        "Buy Avg": summary.get("buy_avg"),
        "Invested": summary.get("invested"),
        "Present": summary.get("present_value"),
        "LTP": summary.get("ltp"),
        "P&L": summary.get("pnl"),
        "P&L %": summary.get("pnl_pct"),
    }
    if show_metadata:
        row["Age"] = summary.get("present_age") or summary.get("age_days")
        row["Trade Type"] = summary.get("trade_type")
    return pd.DataFrame([row])


def _summary_column_config() -> dict[str, Any]:
    return {
        "Qty": st.column_config.NumberColumn("Qty", width="small", format="%d"),
        "Buy Avg": st.column_config.NumberColumn("Buy Avg", width="small", format="%.2f"),
        "Entry Avg": st.column_config.NumberColumn("Entry Avg", width="small", format="%.2f"),
        "Invested": st.column_config.NumberColumn("Invested", width="small", format="%.2f"),
        "Present": st.column_config.NumberColumn("Present", width="small", format="%.2f"),
        "LTP": st.column_config.NumberColumn("LTP", width="small", format="%.2f"),
        "Exit Date": st.column_config.DateColumn("Exit Date", width="small"),
        "Exit Price": st.column_config.NumberColumn("Exit Price", width="small", format="%.2f"),
        "P&L": st.column_config.NumberColumn("P&L", width="small", format="%.2f"),
        "P&L %": st.column_config.NumberColumn("P&L %", width="small", format="%.2f%%"),
        "Age": st.column_config.TextColumn("Age", width="medium"),
        "Trade Type": st.column_config.TextColumn("Trade Type", width="small"),
    }

def _summary_expander_label(summary: pd.Series, batch_count: int) -> str:
    return (
        f"{summary.get('symbol', '-')}"
        
    )


def _row_id(row: pd.Series) -> Any:
    return row.get("id")


def _row_has_id(row: pd.Series) -> bool:
    row_id = _row_id(row)
    return row_id is not None and not pd.isna(row_id)


def _float_input_value(value: Any, default: float = 0.0) -> float:
    converted = pd.to_numeric(value, errors="coerce")
    if pd.isna(converted):
        return default
    return float(converted)


def _int_input_value(value: Any, default: int = 0) -> int:
    converted = pd.to_numeric(value, errors="coerce")
    if pd.isna(converted):
        return default
    return int(converted)


def _date_input_value(value: Any) -> date:
    parsed = _parse_trade_date(value)
    return parsed or date.today()


def _recompute_breakdown_record(record: dict[str, Any], ltp_by_symbol: dict[str, float]) -> dict[str, Any]:
    record = _json_safe_record(record)
    symbol_key = str(record.get("symbol") or "").upper().strip()
    ltp = _lookup_ltp(ltp_by_symbol, symbol_key, record.get("ltp"))
    ltp = _record_numeric_value(ltp)
    if ltp is not None:
        record["ltp"] = ltp

    row_type = str(record.get("row_type") or "").upper()
    if record.get("trade_date") is not None:
        record["trade_date"] = _normalize_trade_date(record.get("trade_date"))
        record["age_days"] = _holding_age_days(record.get("trade_date"))
        record["present_age"] = _holding_present_age(record.get("trade_date"))

    if row_type == "SUMMARY":
        total_qty = _record_integer_value(record.get("total_qty"))
        buy_avg = _record_numeric_value(record.get("buy_avg"))
        if total_qty is not None and buy_avg is not None:
            record["invested"] = total_qty * buy_avg
        if total_qty is not None and ltp is not None:
            record["present_value"] = total_qty * ltp
        if record.get("present_value") is not None and record.get("invested") is not None:
            record["pnl"] = float(record["present_value"]) - float(record["invested"])
        if record.get("pnl") is not None and record.get("invested") not in (None, 0):
            record["pnl_pct"] = float(record["pnl"]) / float(record["invested"]) * 100

    if row_type == "BATCH":
        batch_qty = _record_integer_value(record.get("batch_qty"))
        batch_price = _record_numeric_value(record.get("batch_price"))
        if batch_qty is not None and ltp is not None:
            record["present_value"] = batch_qty * ltp
        if batch_qty is not None and batch_price is not None and ltp is not None:
            record["batch_pnl"] = batch_qty * (ltp - batch_price)
        if batch_price not in (None, 0) and ltp is not None:
            record["batch_pnl_pct"] = (ltp - float(batch_price)) / float(batch_price) * 100

    return record


def _batch_totals(batch_df: pd.DataFrame) -> tuple[int, float]:
    """Return the held quantity and invested amount of a symbol's batches."""
    if batch_df.empty:
        return 0, 0.0
    qty = pd.to_numeric(batch_df.get("batch_qty", pd.Series(dtype=float)), errors="coerce").fillna(0)
    if "holding_status" in batch_df.columns:
        exited_rows = batch_df["holding_status"].apply(_is_exited_status)
        exit_qty = pd.to_numeric(
            batch_df.get("exit_qty", pd.Series(index=batch_df.index, dtype=float)), errors="coerce"
        ).fillna(0)
        qty = qty.where(~exited_rows, (qty - exit_qty).clip(lower=0))
    price = pd.to_numeric(batch_df.get("batch_price", pd.Series(dtype=float)), errors="coerce").fillna(0)
    return int(qty.sum()), float((qty * price).sum())


def _split_symbol_rows(symbol_df: pd.DataFrame) -> dict[tuple[str, bool], list[pd.Series]]:
    """Group a stock's rows by (row type, is exited)."""
    groups: dict[tuple[str, bool], list[pd.Series]] = {
        (kind, exited): [] for kind in ("SUMMARY", "BATCH") for exited in (False, True)
    }
    for _, row in symbol_df.iterrows():
        kind = str(row.get("row_type") or "").upper().strip()
        if kind in {"SUMMARY", "BATCH"}:
            groups[kind, _is_exited_status(row.get("holding_status"))].append(row)
    return groups


def _summary_matches_batches(symbol_df: pd.DataFrame) -> bool:
    """Check that a stock's summaries agree with its batches."""
    symbol = _normalized_symbol_value(symbol_df.iloc[0].get("symbol"))
    plan = plan_breakdown_summaries(symbol, symbol_df, symbol_df, {})
    current = {_row_id(row): row for _, row in symbol_df.iterrows()}
    return not plan["inserts"] and not plan["deletes"] and all(
        _int_input_value(current[row_id].get("total_qty")) == record["total_qty"]
        and abs(_float_input_value(current[row_id].get("buy_avg")) - record["buy_avg"]) < 0.01
        and _is_exited_status(current[row_id].get("holding_status"))
        == _is_exited_status(record["holding_status"])
        and record.get("trade_type") in (None, _trade_type(current[row_id].get("trade_type")))
        for row_id, record in plan["updates"].items()
    )


def _summary_type(trade_type: Any) -> str:
    """Return the trade type of the summary a batch belongs to; bonus shares count as CNC."""
    text = _trade_type(trade_type)
    if " + " in text:
        return ""  # A summary saved for several trade types, before each had its own.
    return DEFAULT_TRADE_TYPE if text == "BONUS" else text


def _save_form_edit(row_id: Any, values: dict[str, Any], ltp_by_symbol: dict[str, float]) -> bool:
    """Save a form with the checks used by the breakdown grid; return False if rejected."""
    original_df = build_breakdown_editor_rows(_holdings_breakdown_state_df())
    key = None if row_id is None else _breakdown_row_key(row_id)
    if key is not None and not original_df[BREAKDOWN_EDITOR_ID_COLUMN].eq(key).any():
        st.error("This row is no longer in the breakdown. Click Fetch Holdings to reload it.")
        return False
    today_order_ids = {
        event["order_id"]
        for event in _today_holdings_order_events(st.session_state.get(TODAY_ORDERS_STATE_KEY, []))
    }
    plan = plan_breakdown_edits(
        original_df, apply_breakdown_row_edit(original_df, key, values), today_order_ids
    )
    for error in plan["errors"]:
        st.error(error)
    if plan["errors"]:
        return False
    try:
        warning = save_breakdown_edits(original_df, plan, ltp_by_symbol)
    except Exception as exc:
        st.error(f"Could not save: {exc}")
        return False
    if warning:
        st.warning(warning)
    _refresh_holdings_breakdown_state_for_symbols(sorted(plan["symbols"]))
    st.session_state[HOLDINGS_BREAKDOWN_VIEW_STATE_KEY] = True
    st.session_state.pop("holdings_breakdown_editor", None)
    return True


def _render_summary_form(summary: pd.Series, *, key_prefix: str, ltp_by_symbol: dict[str, float]) -> None:
    row_id = _row_id(summary)
    with st.form(f"{key_prefix}_summary_form"):
        input_cols = st.columns([1.2, 1.2, 0.9, 0.9, 4])
        with input_cols[0]:
            total_qty = st.number_input("Total Qty", value=_int_input_value(summary.get("total_qty")), step=1)
        with input_cols[1]:
            buy_avg = st.number_input("Buy Avg", value=_float_input_value(summary.get("buy_avg")), format="%.2f")
        with input_cols[2]:
            submitted = st.form_submit_button("Save holding", type="primary")
        with input_cols[3]:
            cancelled = st.form_submit_button("Cancel")

    if cancelled:
        st.session_state.pop("holdings_breakdown_editor", None)
        st.rerun()

    if submitted and _save_form_edit(
        row_id, {"Total Qty": total_qty, "Buy Avg": buy_avg}, ltp_by_symbol
    ):
        st.rerun()


def _render_batch_form(
    batch: pd.Series | None,
    *,
    key_prefix: str,
    summary: pd.Series,
    ltp_by_symbol: dict[str, float],
) -> None:
    is_edit = batch is not None
    source = batch if batch is not None else summary
    with st.form(f"{key_prefix}_batch_form"):
        input_cols = st.columns([1.2, 1.1, 1.1, 0.9, 0.8, 0.8, 3])
        with input_cols[0]:
            trade_date = st.date_input("Date", value=_date_input_value(source.get("trade_date")))
        with input_cols[1]:
            batch_qty = st.number_input("Batch Qty", value=_int_input_value(source.get("batch_qty")), step=1)
        with input_cols[2]:
            batch_price = st.number_input("Batch Price", value=_float_input_value(source.get("batch_price")), format="%.2f")
        with input_cols[3]:
            trade_type = st.text_input(
                "Trade Type",
                value=(_trade_type(batch.get("trade_type")) if is_edit else "") or DEFAULT_TRADE_TYPE,
            )
        with input_cols[4]:
            submitted = st.form_submit_button("Save batch", type="primary")
        with input_cols[5]:
            cancelled = st.form_submit_button("Cancel")

    if cancelled:
        st.session_state.pop("holdings_breakdown_editor", None)
        st.rerun()

    if submitted:
        values = {
            "Date": pd.Timestamp(trade_date),
            "Batch Qty": batch_qty,
            "Batch Price": batch_price,
            "Trade Type": trade_type,
        }
        if not is_edit:
            values |= {
                "Symbol": summary.get("symbol"),
                "Sector": summary.get("sector"),
                "ISIN": summary.get("isin"),
            }
        if _save_form_edit(_row_id(batch) if is_edit else None, values, ltp_by_symbol):
            st.rerun()


def _exit_quantity_for_row(row: pd.Series) -> int:
    return _int_input_value(row.get("exit_qty"), _int_input_value(row.get("batch_qty"), _int_input_value(row.get("total_qty"))))


def _exit_batch_record(row: pd.Series, exit_date: date, exit_price: float, exit_qty: int) -> dict[str, Any]:
    batch_price = _record_numeric_value(row.get("batch_price"))
    invested = exit_qty * batch_price if batch_price is not None else None
    exit_value = exit_qty * exit_price
    batch_pnl = exit_value - invested if invested is not None else None
    batch_pnl_pct = batch_pnl / invested * 100 if batch_pnl is not None and invested else None

    return {
        "row_type": "BATCH",
        "symbol": row.get("symbol"),
        "sector": row.get("sector"),
        "isin": row.get("isin"),
        "trade_date": row.get("trade_date"),
        "trade_type": row.get("trade_type"),
        "batch_qty": exit_qty,
        "batch_price": batch_price,
        "present_value": exit_value,
        "batch_pnl": batch_pnl,
        "batch_pnl_pct": batch_pnl_pct,
        "holding_status": "Exited",
        "exit_date": _normalize_trade_date(exit_date),
        "exit_price": exit_price,
        "exit_qty": exit_qty,
        ORDER_SOURCE_COLUMN: row.get(ORDER_SOURCE_COLUMN),
    }


def _batch_fifo_sort_key(row: pd.Series) -> tuple[date, int]:
    trade_date = _parse_trade_date(row.get("trade_date")) or date.max
    row_id = _row_id(row)
    try:
        numeric_id = int(row_id)
    except (TypeError, ValueError):
        numeric_id = 0
    return (trade_date, numeric_id)


def _active_batch_exit_qty(row: pd.Series) -> int:
    if _is_exited_status(row.get("holding_status")):
        return 0
    return max(_int_input_value(row.get("batch_qty")), 0)


def _sells_as_mtf(trade_type: Any) -> bool:
    """MTF shares are sold as MTF; CNC, bonus and other shares are sold as CNC."""
    return _trade_type(trade_type) == "MTF"


def _fifo_exit_allocations(
    rows: list[pd.Series], exit_qty: int, trade_type: str | None = None
) -> list[tuple[pd.Series, int]]:
    """Take shares from the oldest held batches, only from those of the trade type if given."""
    remaining_qty = int(exit_qty)
    allocations: list[tuple[pd.Series, int]] = []
    batches = [
        row
        for row in rows
        if str(row.get("row_type") or "").upper() == "BATCH"
        and _row_has_id(row)
        and _active_batch_exit_qty(row) > 0
        and (
            not trade_type or _sells_as_mtf(row.get("trade_type")) == _sells_as_mtf(trade_type)
        )
    ]

    for row in sorted(batches, key=_batch_fifo_sort_key):
        if remaining_qty <= 0:
            break
        row_qty = _active_batch_exit_qty(row)
        allocated_qty = min(row_qty, remaining_qty)
        allocations.append((row, allocated_qty))
        remaining_qty -= allocated_qty

    return allocations


def _batch_after_exit(
    row: pd.Series,
    *,
    exit_date: date,
    exit_price: float,
    exit_qty: int,
    ltp_by_symbol: dict[str, float],
    source_order_id: Any = None,
) -> dict[str, Any]:
    """Return the batch with fewer shares, or marked Exited once all of them are sold."""
    batch_qty = _active_batch_exit_qty(row)
    if not 0 < exit_qty <= batch_qty:
        raise ValueError(f"Exit Qty must be between 1 and {batch_qty}.")

    if exit_qty < batch_qty:
        active_record = _recompute_breakdown_record(
            {
                "row_type": "BATCH",
                "symbol": row.get("symbol"),
                "sector": row.get("sector"),
                "isin": row.get("isin"),
                "trade_date": row.get("trade_date"),
                "trade_type": row.get("trade_type"),
                "batch_qty": batch_qty - exit_qty,
                "batch_price": row.get("batch_price"),
                "ltp": row.get("ltp"),
                "holding_status": _held_status(row.get("holding_status")),
                "exit_date": None,
                "exit_price": None,
                "exit_qty": None,
                ORDER_SOURCE_COLUMN: row.get(ORDER_SOURCE_COLUMN),
            },
            ltp_by_symbol,
        )
        return _with_source_order_id(active_record, source_order_id, exit_qty)

    exited_record = _exit_batch_record(row, exit_date, exit_price, exit_qty)
    return _with_source_order_id(exited_record, source_order_id, exit_qty)


def _save_batch_exits(
    symbol: str,
    allocations: list[tuple[pd.Series, int]],
    *,
    exit_date: date,
    exit_price: float,
    ltp_by_symbol: dict[str, float],
    source_order_id: Any = None,
    before_df: pd.DataFrame | None = None,
) -> None:
    updates = {
        _row_id(row): _batch_after_exit(
            row,
            exit_date=exit_date,
            exit_price=exit_price,
            exit_qty=quantity,
            ltp_by_symbol=ltp_by_symbol,
            source_order_id=source_order_id,
        )
        for row, quantity in allocations
    }
    if write_breakdown_rows(
        ltp_by_symbol, updates=updates, recalculate={symbol}, before_df=before_df
    ):
        sync_exited_holdings_index()


def _render_exit_form(
    rows: list[pd.Series],
    *,
    key_prefix: str,
    summary: pd.Series | None = None,
    ltp_by_symbol: dict[str, float] | None = None,
) -> None:
    first_row = rows[0] if rows else pd.Series(dtype=object)
    is_single_batch_exit = len(rows) == 1 and str(first_row.get("row_type") or "").upper() == "BATCH"
    is_summary_fifo_exit = summary is not None and any(str(row.get("row_type") or "").upper() == "BATCH" for row in rows)
    with st.form(f"{key_prefix}_exit_form"):
        input_cols = st.columns([1.2, 1.1, 1.0, 0.8, 0.8, 3])
        with input_cols[0]:
            exit_date = st.date_input("Exit Date", value=date.today())
        with input_cols[1]:
            exit_price = st.number_input(
                "Exit Price",
                value=0.0,
                format="%.2f",
                help="Saved when the whole batch is exited. A partial exit only reduces the batch.",
            )
        with input_cols[2]:
            exit_qty = st.number_input(
                "Exit Qty",
                value=_exit_quantity_for_row(first_row),
                step=1,
                disabled=not (is_single_batch_exit or is_summary_fifo_exit),
            )
        with input_cols[3]:
            submitted = st.form_submit_button("Save exit", type="primary")
        with input_cols[4]:
            cancelled = st.form_submit_button("Cancel")

    if cancelled:
        st.session_state.pop("holdings_breakdown_editor", None)
        st.rerun()

    if submitted:
        batches = [row for row in rows if str(row.get("row_type") or "").upper() == "BATCH"]
        symbol = _normalized_symbol_value(
            first_row.get("symbol") if summary is None else summary.get("symbol")
        )
        try:
            if batches:
                available = sum(_active_batch_exit_qty(row) for row in batches)
                if not 0 < exit_qty <= available:
                    st.error(f"Exit Qty must be between 1 and {available}.")
                    return
                if len({_sells_as_mtf(row.get("trade_type")) for row in batches}) > 1:
                    st.error(
                        "This stock has both CNC and MTF batches. Exit a batch at a time, or use "
                        "Exit shares in the grid above and choose the trade type."
                    )
                    return
                _save_batch_exits(
                    symbol,
                    _fifo_exit_allocations(batches, int(exit_qty)),
                    exit_date=exit_date,
                    exit_price=exit_price,
                    ltp_by_symbol=ltp_by_symbol or {},
                )
            else:
                # A summary without batches keeps the exit details itself.
                record = {
                    "holding_status": "Exited",
                    "exit_date": _normalize_trade_date(exit_date),
                    "exit_price": exit_price,
                    "exit_qty": _exit_quantity_for_row(first_row),
                }
                write_breakdown_rows({}, updates={_row_id(first_row): record})
                sync_exited_holdings_index()
        except Exception as exc:
            st.error(f"Could not finish saving the exit: {exc}")
            return
        _refresh_holdings_breakdown_state_for_symbols([symbol])
        st.session_state[HOLDINGS_BREAKDOWN_VIEW_STATE_KEY] = True
        st.session_state.pop("holdings_breakdown_editor", None)
        st.rerun()


def _empty_add_breakdown_entries_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Symbol": "",
                "Sector": "",
                "Date": date.today(),
                "Trade Type": DEFAULT_TRADE_TYPE,
                "Qty": None,
                "Price": None,
                "Exit?": False,
                "Exit Date": None,
                "Exit Qty": None,
                "Exit Price": None,
                "Source Order ID": "",
                BREAKDOWN_SUGGESTION_COLUMN: "",
                BREAKDOWN_ORDER_QTY_COLUMN: None,
                BREAKDOWN_ORDER_TIMESTAMP_COLUMN: "",
                BREAKDOWN_BATCH_ID_COLUMN: None,
            }
        ]
    )


def _add_breakdown_entries_column_config() -> dict[str, Any]:
    return {
        "Symbol": st.column_config.TextColumn("Symbol", required=True),
        "Sector": st.column_config.TextColumn("Sector"),
        "Date": st.column_config.DateColumn("Date"),
        "Trade Type": st.column_config.TextColumn(
            "Trade Type", help="CNC, MTF, BONUS or your own text. Blank is saved as CNC."
        ),
        "Qty": st.column_config.NumberColumn("Qty", min_value=0, step=1, format="%d"),
        "Price": st.column_config.NumberColumn("Price", min_value=0.0, format="%.2f"),
        "Exit?": st.column_config.CheckboxColumn("Exit?"),
        "Exit Date": st.column_config.DateColumn("Exit Date"),
        "Exit Qty": st.column_config.NumberColumn("Exit Qty", min_value=0, step=1, format="%d"),
        "Exit Price": st.column_config.NumberColumn("Exit Price", min_value=0.0, format="%.2f"),
        "Source Order ID": st.column_config.TextColumn("Source Order ID"),
        BREAKDOWN_SUGGESTION_COLUMN: st.column_config.TextColumn(
            BREAKDOWN_SUGGESTION_COLUMN,
            disabled=True,
        ),
        BREAKDOWN_ORDER_QTY_COLUMN: st.column_config.NumberColumn(
            BREAKDOWN_ORDER_QTY_COLUMN,
            disabled=True,
            format="%d",
        ),
        BREAKDOWN_ORDER_TIMESTAMP_COLUMN: st.column_config.TextColumn(
            BREAKDOWN_ORDER_TIMESTAMP_COLUMN,
            disabled=True,
        ),
        BREAKDOWN_BATCH_ID_COLUMN: st.column_config.NumberColumn(
            BREAKDOWN_BATCH_ID_COLUMN,
            disabled=True,
            format="%d",
        ),
    }


def _has_add_breakdown_entry_values(row: pd.Series) -> bool:
    value_columns = [
        "Symbol",
        "Sector",
        "Qty",
        "Price",
        "Exit Qty",
        "Exit Price",
    ]
    return any(pd.notna(row.get(column)) and str(row.get(column)).strip() != "" for column in value_columns)


def _canonical_symbol_isin(symbol_df: pd.DataFrame) -> str | None:
    if symbol_df.empty or "isin" not in symbol_df.columns:
        return None

    candidates = symbol_df.copy()
    candidates["_isin_key"] = candidates["isin"].apply(_json_safe_value)
    candidates = candidates[candidates["_isin_key"].notna()]
    if candidates.empty:
        return None

    if "row_type" in candidates.columns:
        summary_rows = candidates[
            candidates["row_type"].astype(str).str.upper().str.strip().eq("SUMMARY")
        ]
        if not summary_rows.empty:
            return str(summary_rows.iloc[0]["_isin_key"]).upper().strip()

    return str(candidates.iloc[0]["_isin_key"]).upper().strip()


def _canonical_symbol_sector(symbol_df: pd.DataFrame) -> str | None:
    if symbol_df.empty or "sector" not in symbol_df.columns:
        return None

    summary_rows = symbol_df[
        symbol_df.get("row_type", pd.Series(index=symbol_df.index, dtype=object))
        .astype(str)
        .str.upper()
        .str.strip()
        .eq("SUMMARY")
    ]
    if summary_rows.empty:
        return None

    sector = _json_safe_value(summary_rows.iloc[0].get("sector"))
    return str(sector).strip() if sector is not None else None


def _unbatched_summaries(symbol_df: pd.DataFrame) -> list[pd.Series]:
    """Return the held summaries whose shares have no batches."""
    if symbol_df.empty or "row_type" not in symbol_df.columns:
        return []
    rows = _split_symbol_rows(symbol_df)
    owners = _batch_owner_ids(symbol_df)
    batched = {
        owners.get(_breakdown_row_key(_row_id(row)))
        for row in rows["BATCH", False]
        if _active_batch_exit_qty(row) > 0
    }
    return [
        row
        for row in rows["SUMMARY", False]
        if _int_input_value(row.get("total_qty")) > 0
        and _breakdown_row_key(_row_id(row)) not in batched
    ]


def _is_for_summary(batch: Any, summary: Any) -> bool:
    """Tell whether a batch's shares count towards a summary; a blank type fits any."""
    types = {_summary_type(batch.get("trade_type")), _summary_type(summary.get("trade_type"))} - {""}
    return len(types) < 2


def _missing_batches_errors(
    symbol: str, unbatched_summaries: list[Any], new_batches: list[Any]
) -> list[str]:
    """Reject new batches that would replace a summary holding more shares than they do."""
    errors = []
    for summary in unbatched_summaries:
        held = _int_input_value(summary.get("total_qty"))
        added = sum(
            _int_input_value(batch.get("batch_qty"))
            for batch in new_batches
            if _is_for_summary(batch, summary)
        )
        if 0 < added < held:
            errors.append(
                f"{symbol}: the summary holds {held} share(s) without batches. "
                "Add batches for all of them."
            )
    return errors


def _insert_added_breakdown_entries(entries_df: pd.DataFrame, ltp_by_symbol: dict[str, float]) -> list[str]:
    """Save each entry as a new batch; existing batches are never changed."""
    entries = [row for _, row in entries_df.iterrows() if _has_add_breakdown_entry_values(row)]
    existing_df = load_holdings_breakdown_for_symbols(
        sorted({_normalized_symbol_value(row.get("Symbol")) for row in entries} - {""})
    )
    errors: list[str] = []
    inserts: list[dict[str, Any]] = []
    updates: dict[Any, dict[str, Any]] = {}
    symbol_dfs: dict[str, pd.DataFrame] = {}

    for number, row in enumerate(entries, start=1):
        symbol = _normalized_symbol_value(row.get("Symbol"))
        if not symbol:
            errors.append(f"Row {number}: Symbol is required.")
            continue
        if symbol not in symbol_dfs:
            symbol_dfs[symbol] = (
                existing_df[existing_df["symbol"].apply(_normalized_symbol_value).eq(symbol)]
                if "symbol" in existing_df.columns
                else pd.DataFrame()
            )
        quantity = _record_numeric_value(row.get("Qty"))
        price = _record_numeric_value(row.get("Price"))
        trade_type = _trade_type(row.get("Trade Type"))
        if quantity is None or price is None:
            errors.append(f"Row {number}: Qty and Price are required.")
            continue
        if quantity <= 0 or quantity != int(quantity):
            errors.append(f"Row {number}: enter a whole Qty above 0.")
            continue
        if _zero_price_requires_bonus(price) and (price < 0 or not _is_bonus_trade_type(trade_type)):
            errors.append(f"Row {number}: Price is zero. Set Trade Type to BONUS if these are bonus shares.")
            continue
        trade_date = _date_input_value(row.get("Date"))
        if trade_date > date.today():
            errors.append(f"Row {number}: Date is in the future.")
            continue
        record: dict[str, Any] = {
            "row_type": "BATCH",
            "symbol": symbol,
            "isin": _canonical_symbol_isin(symbol_dfs[symbol]),
            "sector": _json_safe_value(row.get("Sector")) or _canonical_symbol_sector(symbol_dfs[symbol]),
            "trade_date": trade_date,
            "trade_type": trade_type,
            "batch_qty": int(quantity),
            "batch_price": price,
            "ltp": _lookup_ltp(ltp_by_symbol, symbol),
        }
        if bool(row.get("Exit?")):
            exit_date = _parse_trade_date(row.get("Exit Date"))
            exit_price = _record_numeric_value(row.get("Exit Price"))
            exit_qty = _record_integer_value(row.get("Exit Qty"))
            if exit_date is None or exit_price is None or exit_qty is None:
                errors.append(f"Row {number}: Exit Date, Exit Qty, and Exit Price are required for exits.")
                continue
            if exit_qty != quantity:
                errors.append(f"Row {number}: Exit Qty must equal Qty. Enter shares still held as another row.")
                continue
            record["trade_date"] = trade_date.isoformat()
            record = _exit_batch_record(pd.Series(record), exit_date, exit_price, exit_qty)
        else:
            record = _recompute_breakdown_record(record, ltp_by_symbol)
        inserts.append(_with_source_order_id(record, str(row.get("Source Order ID") or "").strip()))

    for symbol, symbol_df in symbol_dfs.items():
        rows = _split_symbol_rows(symbol_df)
        errors += _missing_batches_errors(
            symbol,
            _unbatched_summaries(symbol_df),
            [
                record
                for record in inserts
                if record["symbol"] == symbol
                and not _is_exited_status(record.get("holding_status"))
            ],
        )
        isin = _canonical_symbol_isin(symbol_df)
        if isin:
            for row in [*rows["SUMMARY", False], *rows["BATCH", False]]:
                if not _json_safe_value(row.get("isin")):
                    updates[_row_id(row)] = {"isin": isin}
    if errors:
        raise ValueError(" ".join(errors))

    write_breakdown_rows(
        ltp_by_symbol,
        inserts=inserts,
        updates=updates,
        recalculate=set(symbol_dfs),
        before_df=existing_df,
    )
    return sorted(symbol_dfs)


def _render_add_holdings_breakdown_entries_form(
    ltp_by_symbol: dict[str, float],
    suggested_entries: pd.DataFrame | None = None,
) -> list[str]:
    with st.form("add_holdings_breakdown_entries_form"):
        entries_df = (
            suggested_entries.copy()
            if suggested_entries is not None and not suggested_entries.empty
            else pd.DataFrame()
        )
        blank_row = _empty_add_breakdown_entries_df()
        if entries_df.empty:
            entries_df = blank_row
        else:
            for column in blank_row.columns:
                if column not in entries_df.columns:
                    entries_df[column] = blank_row.iloc[0][column]
            entries_df = pd.concat([entries_df, blank_row], ignore_index=True)
        entries_df = st.data_editor(
            entries_df,
            width="stretch",
            hide_index=True,
            num_rows="dynamic",
            column_config=_add_breakdown_entries_column_config(),
            key=(
                "holdings_breakdown_add_entries_editor_"
                + hashlib.sha1(
                    entries_df.fillna("").astype(str).to_csv(index=False).encode("utf-8")
                ).hexdigest()[:10]
            ),
        )
        submitted = st.form_submit_button("Save entries", type="primary")

    if not submitted:
        return []

    st.session_state[ORDER_SYNC_SKIPPED_SELLS_STATE_KEY] = []
    affected_symbols = _save_holdings_breakdown_entries(entries_df, ltp_by_symbol)
    for message in st.session_state.get(ORDER_SYNC_SKIPPED_SELLS_STATE_KEY, []):
        st.warning(message)
    return affected_symbols


def _render_symbol_discrepancy_forms(
    suggested_entries: pd.DataFrame,
    ltp_by_symbol: dict[str, float],
) -> list[str]:
    """Render one stacked form and Save button per symbol for discrepancy verification."""
    if suggested_entries is None or suggested_entries.empty or "Symbol" not in suggested_entries.columns:
        return []

    blank_row = _empty_add_breakdown_entries_df()
    prepared_df = suggested_entries.copy()
    for column in blank_row.columns:
        if column not in prepared_df.columns:
            prepared_df[column] = blank_row.iloc[0][column]
    # The editor rejects text columns that hold only blanks, such as an unknown sector.
    for column in (
        "Symbol",
        "Sector",
        "Source Order ID",
        BREAKDOWN_SUGGESTION_COLUMN,
        BREAKDOWN_ORDER_TIMESTAMP_COLUMN,
    ):
        prepared_df[column] = prepared_df[column].fillna("").astype(str)
    for column in ("Qty", "Price", "Exit Qty", "Exit Price", BREAKDOWN_BATCH_ID_COLUMN):
        prepared_df[column] = pd.to_numeric(prepared_df[column], errors="coerce")
    prepared_df["Trade Type"] = prepared_df["Trade Type"].fillna("").astype(str)
    prepared_df["_symbol_key"] = prepared_df["Symbol"].apply(_normalized_symbol_value)
    prepared_df = prepared_df[prepared_df["_symbol_key"].ne("")]
    if prepared_df.empty:
        return []

    affected_symbols: list[str] = []
    for symbol in sorted(prepared_df["_symbol_key"].unique()):
        symbol_df = (
            prepared_df[prepared_df["_symbol_key"] == symbol]
            .drop(columns=["_symbol_key"])
            .reset_index(drop=True)
        )
        editor_sig = hashlib.sha1(
            symbol_df.fillna("").astype(str).to_csv(index=False).encode("utf-8")
        ).hexdigest()[:10]
        with st.container(border=True):
            st.markdown(f"**{symbol}** — {len(symbol_df)} row(s)")
            with st.form(f"verify_discrepancy_form_{symbol}"):
                edited_df = st.data_editor(
                    symbol_df,
                    width="stretch",
                    hide_index=True,
                    num_rows="dynamic",
                    column_config=_add_breakdown_entries_column_config(),
                    key=f"verify_discrepancy_editor_{symbol}_{editor_sig}",
                )
                submitted = st.form_submit_button(f"Save {symbol}", type="primary")
            if submitted:
                st.session_state[ORDER_SYNC_SKIPPED_SELLS_STATE_KEY] = []
                affected_symbols.extend(
                    _save_holdings_breakdown_entries(edited_df, ltp_by_symbol)
                )
                for message in st.session_state.get(ORDER_SYNC_SKIPPED_SELLS_STATE_KEY, []):
                    st.warning(message)
    return sorted(set(affected_symbols))


def build_breakdown_editor_rows(
    breakdown_df: pd.DataFrame,
    ltp_by_symbol: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Return every breakdown row with its editable and calculated fields."""
    columns = [
        BREAKDOWN_EDITOR_ID_COLUMN,
        "Row Type",
        *BREAKDOWN_EDITOR_FIELDS,
        *BREAKDOWN_EDITOR_CALCULATED_COLUMNS,
    ]
    if breakdown_df.empty or not {"id", "symbol", "row_type"}.issubset(breakdown_df.columns):
        return pd.DataFrame(columns=columns)

    source_df = breakdown_df[breakdown_df["id"].notna()].reset_index(drop=True)
    enriched_df, _ = enrich_holdings_breakdown_with_ltp(source_df, ltp_by_symbol or {})
    blank = pd.Series(index=source_df.index, dtype=object)
    row_type = source_df["row_type"].astype(str).str.upper().str.strip()
    is_summary = row_type.eq("SUMMARY")
    editor_df = pd.DataFrame(
        {BREAKDOWN_EDITOR_ID_COLUMN: source_df["id"].apply(_breakdown_row_key), "Row Type": row_type}
    )
    for column, (field, kind) in BREAKDOWN_EDITOR_FIELDS.items():
        values = source_df.get(field, blank).apply(lambda value: _breakdown_editor_value(value, kind))
        if kind == "date":
            editor_df[column] = pd.to_datetime(values)
        elif kind in {"integer", "number"}:
            editor_df[column] = pd.to_numeric(values).astype(float)
        else:
            editor_df[column] = values.fillna("").astype(str)

    # Show these exactly as stored; edits are still compared in their usual form.
    for column in ("Status", "Trade Type"):
        editor_df[column] = source_df.get(BREAKDOWN_EDITOR_FIELDS[column][0], blank).apply(
            lambda value: str(_json_safe_value(value) or "").strip()
        )

    held_quantity = editor_df["Exit Qty"].where(
        editor_df["Status"].apply(_is_exited_status), editor_df["Batch Qty"]
    )
    for column, summary_values, batch_values in (
        ("Invested", enriched_df.get("invested", blank), held_quantity * editor_df["Batch Price"]),
        ("LTP", enriched_df.get("ltp", blank), enriched_df.get("ltp", blank)),
        ("Present", enriched_df.get("present_value", blank), enriched_df.get("present_value", blank)),
        ("P&L", enriched_df.get("pnl", blank), enriched_df.get("batch_pnl", blank)),
        ("P&L %", enriched_df.get("pnl_pct", blank), enriched_df.get("batch_pnl_pct", blank)),
    ):
        editor_df[column] = pd.to_numeric(
            summary_values.where(is_summary, batch_values), errors="coerce"
        ).astype(float)
    editor_df["Age"] = source_df.get("present_age", blank).fillna("").astype(str)
    return (
        editor_df.assign(_is_batch=~is_summary)
        .sort_values(["Symbol", "_is_batch", "Date"], kind="stable")
        .drop(columns="_is_batch")
        .reset_index(drop=True)[columns]
    )


def _breakdown_row_key(row_id: Any) -> str:
    """Return a row ID as text, without the ".0" pandas adds to IDs read as floats."""
    if isinstance(row_id, float) and row_id.is_integer():
        row_id = int(row_id)
    return str(row_id)


def _missing_statuses(df: pd.DataFrame) -> pd.Series:
    """Work out the status of rows saved without one; blank where it isn't certain.

    A row with shares is held, unless its exit details may mean all of them are sold. A summary
    without shares is exited when all of its batches are.
    """
    owners = _batch_owner_ids(df)
    batch_statuses: dict[str, list[bool]] = {}
    for _, row in df.iterrows():
        owner = owners.get(_breakdown_row_key(row.get("id")))
        if owner:
            batch_statuses.setdefault(owner, []).append(_is_exited_status(row.get("holding_status")))

    def _status(row: pd.Series) -> str:
        if str(_json_safe_value(row.get("holding_status")) or "").strip():
            return ""
        is_summary = str(row.get("row_type") or "").upper().strip() == "SUMMARY"
        if any(
            _json_safe_value(row.get(field)) is not None
            for field in ("exit_date", "exit_qty", "exit_price")
        ) and (is_summary or not _is_partial_exit(row)):
            return ""
        if _int_input_value(row.get("total_qty" if is_summary else "batch_qty")) > 0:
            return HELD_STATUS
        exits = batch_statuses.get(_breakdown_row_key(row.get("id")), [])
        return "Exited" if is_summary and exits and all(exits) else ""

    return pd.Series([_status(row) for _, row in df.iterrows()], index=df.index, dtype=object)


def _breakdown_editor_value(value: Any, kind: str) -> Any:
    if kind == "date":
        return _normalize_trade_date(value)
    if kind in {"integer", "number"}:
        return _record_numeric_value(value)
    text = str(_json_safe_value(value) or "")
    if kind == "code":
        text = text.upper().strip()
    if kind == "status":
        # The Supabase filters look for exactly "Exited".
        text = text.strip()
        text = {"EXITED": "Exited", HELD_STATUS.upper(): HELD_STATUS}.get(text.upper(), text)
    return text or None


def _breakdown_editor_records(editor_df: pd.DataFrame) -> list[dict[str, Any]]:
    records = []
    for _, row in editor_df.iterrows():
        row_id = row.get(BREAKDOWN_EDITOR_ID_COLUMN)
        records.append(
            {
                "id": row_id if isinstance(row_id, str) else None,
                "row_type": row.get("Row Type") if isinstance(row_id, str) else "BATCH",
                **{
                    field: _breakdown_editor_value(row.get(column), kind)
                    for column, (field, kind) in BREAKDOWN_EDITOR_FIELDS.items()
                },
            }
        )
    return records


def plan_breakdown_edits(
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
    today_order_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Compare edited rows with the saved ones; return the writes needed and any errors."""
    today_order_ids = today_order_ids or set()
    originals = {record["id"]: record for record in _breakdown_editor_records(original_df)}
    updates: dict[str, dict[str, Any]] = {}
    inserts: list[dict[str, Any]] = []
    errors: list[str] = []
    result: list[dict[str, Any]] = []
    recalculate: set[str] = set()
    fields = [field for field, _ in BREAKDOWN_EDITOR_FIELDS.values()]
    column_by_field = {field: column for column, (field, _) in BREAKDOWN_EDITOR_FIELDS.items()}

    edited_records = _breakdown_editor_records(edited_df)
    for record in edited_records:
        original = originals.get(record["id"])
        if original is None and all(record[field] is None for field in fields):
            continue  # A row added in the editor but left blank.
        changes = {
            field: record[field]
            for field in fields
            if original is None or record[field] != original[field]
        }
        if (
            original
            and _is_exited_status(original["holding_status"])
            and not _is_exited_status(record["holding_status"])
            and not (record["row_type"] == "BATCH" and _is_partial_exit(record))
        ):
            # Reopening a row also clears its exit details, unless part of it was sold.
            for field in ("exit_date", "exit_qty", "exit_price"):
                record[field] = None
                if original[field] is not None:
                    changes[field] = None
        # Cleared fields go back to their usual values.
        if original and "holding_status" in changes and record["holding_status"] is None:
            record["holding_status"] = changes["holding_status"] = HELD_STATUS
        if (
            original
            and "trade_type" in changes
            and record["trade_type"] is None
            and record["row_type"] == "BATCH"
            and not _is_option_row(record)
        ):
            record["trade_type"] = changes["trade_type"] = DEFAULT_TRADE_TYPE
        result.append(record)
        if not changes:
            continue

        symbol = record["symbol"]
        is_batch = record["row_type"] == "BATCH"
        label = f"{symbol or 'New row'} ({record['trade_date'] or 'no date'})"
        if not symbol:
            errors.append(f"{label}: enter a symbol.")
        for field in ("trade_date", "exit_date"):
            if field in changes and (record[field] or "") > date.today().isoformat():
                errors.append(f"{label}: {column_by_field[field]} is in the future.")
        if is_batch:
            if record["trade_date"] is None and "trade_date" in changes:
                errors.append(f"{label}: enter a Date.")
            if {"batch_qty", "batch_price", "trade_type"} & set(changes):
                quantity, price = record["batch_qty"], record["batch_price"]
                if quantity is None or quantity <= 0 or quantity != int(quantity):
                    errors.append(f"{label}: enter a whole Batch Qty above 0, or delete the row.")
                if price is None or price < 0:
                    errors.append(f"{label}: enter a Batch Price.")
                elif price == 0 and not _is_bonus_trade_type(record["trade_type"]):
                    errors.append(f"{label}: Batch Price is zero. Set Trade Type to BONUS if it is one.")
            if {"holding_status", "batch_qty", "exit_date", "exit_qty", "exit_price"} & set(changes):
                exit_values = [record[field] for field in ("exit_date", "exit_qty", "exit_price")]
                if _is_exited_status(record["holding_status"]):
                    if None in exit_values:
                        errors.append(f"{label}: Exited needs an Exit Date, Exit Qty and Exit Price.")
                    elif record["exit_qty"] != record["batch_qty"]:
                        errors.append(
                            f"{label}: Exited needs Exit Qty equal to Batch Qty. "
                            "For a partial sell, use Hldg; Batch Qty is the shares still held."
                        )
                elif any(value is not None for value in exit_values) and not _is_partial_exit(record):
                    errors.append(
                        f"{label}: Exit Qty equals Batch Qty, so the whole batch is sold. "
                        "Set Status to Exited, or correct the quantities."
                        if record["exit_qty"]
                        else f"{label}: enter an Exit Qty, or clear the other exit fields."
                    )
            if any(changes.get(field) is not None for field in ("total_qty", "buy_avg")):
                errors.append(f"{label}: Total Qty and Buy Avg belong to summary rows.")
        elif any(changes.get(field) is not None for field in ("batch_qty", "batch_price")):
            errors.append(f"{label}: Batch Qty and Batch Price belong to batch rows.")
        elif {"total_qty", "buy_avg"} & set(changes):
            quantity, average = record["total_qty"], record["buy_avg"]
            if quantity is None or quantity < 0 or quantity != int(quantity):
                errors.append(f"{label}: enter a whole Total Qty.")
            if average is None or average < 0:
                errors.append(f"{label}: enter a Buy Avg.")

        if original:
            order_ids = _source_order_ids(original[ORDER_SOURCE_COLUMN]) & today_order_ids
            if order_ids and (
                "symbol" in changes or order_ids - _source_order_ids(record[ORDER_SOURCE_COLUMN])
            ):
                errors.append(
                    f"{label}: today's orders use this batch, so its Symbol and Source Order IDs "
                    "can't change today. The next Fetch Holdings would save the orders again."
                )
            updates[record["id"]] = changes
        else:
            inserts.append(record)
        if is_batch and {
            "symbol", "batch_qty", "batch_price", "trade_type", "holding_status", "exit_qty",
        } & set(changes):
            recalculate.update(filter(None, (symbol, original and original["symbol"])))

    kept_ids = {record["id"] for record in edited_records}
    deletes = [row_id for row_id in originals if row_id not in kept_ids]
    for row_id in deletes:
        original = originals[row_id]
        if original["row_type"] == "BATCH":
            recalculate.add(original["symbol"])
        if _source_order_ids(original[ORDER_SOURCE_COLUMN]) & today_order_ids:
            errors.append(
                f"{original['symbol']}: a batch used by one of today's orders can't be deleted "
                "today, because the next Fetch Holdings would save the order again."
            )

    def _group(records: Any, row_type: str) -> dict[str, list[dict[str, Any]]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            if record["row_type"] == row_type and record["symbol"]:
                groups.setdefault(record["symbol"], []).append(record)
        return groups

    old_summaries, old_batches = (_group(originals.values(), kind) for kind in ("SUMMARY", "BATCH"))
    summaries, batches = (_group(result, kind) for kind in ("SUMMARY", "BATCH"))


    def _held(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [record for record in records if not _is_exited_status(record["holding_status"])]

    def _clashes(records: list[dict[str, Any]]) -> int:
        """Count held summaries that share a trade type; a blank type clashes with any."""
        types = [_summary_type(record["trade_type"]) for record in _held(records)]
        return len(types) - len(set(types)) + ("" in types and len(set(types)) > 1)

    # The saved batches of every summary, by row ID.
    owners = _batch_owners(original_df)
    row_ids = original_df[BREAKDOWN_EDITOR_ID_COLUMN]
    batch_ids_by_summary: dict[str, set[str]] = {}
    for index, owner in owners.items():
        batch_ids_by_summary.setdefault(row_ids[owner], set()).add(row_ids[index])
    held_batch_ids = {row["id"] for rows in old_batches.values() for row in _held(rows)}
    touched = set(recalculate)
    for row_id in [*updates, *deletes]:
        touched.add(originals[row_id]["symbol"])
    touched.update(record["symbol"] for record in result if record["id"] in updates)
    touched.discard(None)
    summary_isins = {
        record["isin"]: record["symbol"]
        for records in summaries.values()
        for record in records
        if record["isin"]
    }
    for symbol in sorted(touched):
        if _clashes(summaries.get(symbol, [])) > _clashes(old_summaries.get(symbol, [])):
            errors.append(f"{symbol}: it already has a summary row for this trade type.")
        if any(
            (batch_ids := batch_ids_by_summary.get(summary["id"]))
            and not any(
                (batch["id"] in batch_ids or batch["id"] is None)
                and (batch["symbol"] == symbol or (batch["isin"] and batch["isin"] == summary["isin"]))
                for rows in batches.values()
                for batch in rows
            )
            for summary in summaries.get(symbol, [])
        ):
            errors.append(
                f"{symbol}: its summary has no batches left. Mark the batches Exited if you sold "
                "them, or delete the summary row to remove the whole stock."
            )
        if symbol in old_summaries and symbol not in summaries and symbol in batches:
            errors.append(f"{symbol}: its batches still need the summary row. Change or delete them too.")
        if symbol in recalculate and symbol not in summaries:
            other_symbol = next(
                (summary_isins[row["isin"]] for row in batches.get(symbol, []) if row["isin"] in summary_isins),
                None,
            )
            if other_symbol:
                errors.append(
                    f"{symbol}: its summary is stored as {other_symbol}. Use the same Symbol on both."
                )
        if symbol in recalculate:
            errors += _missing_batches_errors(
                symbol,
                [
                    row
                    for row in _held(old_summaries.get(symbol, []))
                    if not batch_ids_by_summary.get(row["id"], set()) & held_batch_ids
                ],
                [
                    row
                    for row in _held(batches.get(symbol, []))
                    if row["id"] not in held_batch_ids
                ],
            )

    for record in result:
        changes = updates.get(record["id"], {}) if record["id"] else {}
        if (
            record["row_type"] == "SUMMARY"
            and batch_ids_by_summary.get(record["id"])
        ):
            if {"total_qty", "buy_avg"} & set(changes):
                errors.append(
                    f"{record['symbol']}: Total Qty and Buy Avg are calculated from its batches. "
                    "Edit the batches instead."
                )
            own_batches = [
                batch
                for rows in batches.values()
                for batch in rows
                if batch["id"] in batch_ids_by_summary[record["id"]]
            ]
            is_exited = _is_exited_status(record["holding_status"])
            if own_batches and "holding_status" in changes and is_exited != _is_exited_status(
                originals[record["id"]]["holding_status"]
            ):
                if is_exited != (not _held(own_batches)):
                    errors.append(
                        f"{record['symbol']}: the summary can't be Exited while it has held batches. "
                        "Mark those batches Exited first."
                        if is_exited
                        else f"{record['symbol']}: all batches of this summary are Exited, so it can't "
                        "be held. Change the Status of a batch first."
                    )
                elif is_exited:
                    # Recalculating marks it Exited and also clears its quantity and amounts.
                    del changes["holding_status"]
                    if not changes:
                        del updates[record["id"]]
                    recalculate.add(record["symbol"])
            if "trade_type" in changes:
                batch_types = {
                    _summary_type(batch["trade_type"]) for batch in _held(own_batches) or own_batches
                } - {""}
                if batch_types and _summary_type(record["trade_type"]) not in {"", *batch_types}:
                    errors.append(
                        f"{record['symbol']}: the summary's Trade Type is {record['trade_type']}, but "
                        f"its batches are {', '.join(sorted(batch_types))}. Use the same type on both."
                    )
                recalculate.add(record["symbol"])
    return {
        "updates": updates,
        "inserts": inserts,
        "deletes": deletes,
        "errors": list(dict.fromkeys(errors)),
        "symbols": touched,
        "recalculate": {symbol for symbol in recalculate if symbol in batches},
    }


def save_breakdown_edits(
    original_df: pd.DataFrame,
    plan: dict[str, Any],
    ltp_by_symbol: dict[str, float],
) -> str | None:
    """Write the planned changes and update the affected summaries; return a warning, if any."""


    def _touched_records(editor_df: pd.DataFrame) -> dict[str, dict[str, Any]]:
        return {
            record["id"]: record
            for record in _breakdown_editor_records(editor_df)
            if record["symbol"] in plan["symbols"]
        }

    # The whole table is only read again if the stock's own rows look different.
    for load_rows in (
        lambda: load_holdings_breakdown_for_symbols(sorted(plan["symbols"])),
        load_holdings_breakdown_from_supabase,
    ):
        saved_df = load_rows()
        saved_records = _touched_records(build_breakdown_editor_rows(saved_df))
        if saved_records == _touched_records(original_df):
            break
    else:
        raise ValueError(
            "These holdings changed since the table was opened. Nothing was saved; "
            "check the reloaded rows and edit again."
        )

    def _record(values: dict[str, Any]) -> dict[str, Any]:
        """Add the stored amounts that depend on the edited values."""
        record = _recompute_breakdown_record(values, ltp_by_symbol)
        if _is_exited_status(values["holding_status"]) and values["row_type"] == "BATCH":
            record["present_value"] = values["exit_qty"] * values["exit_price"]
            record.pop("ltp", None)
        return record

    symbol_keys = (
        saved_df["symbol"].apply(_normalized_symbol_value)
        if "symbol" in saved_df.columns
        else pd.Series(dtype=object)
    )
    inserts: list[dict[str, Any]] = []
    for insert in plan["inserts"]:
        symbol_df = saved_df[symbol_keys.eq(insert["symbol"])]
        record = {key: value for key, value in insert.items() if key != "id"}
        record["sector"] = record["sector"] or _canonical_symbol_sector(symbol_df)
        record["isin"] = record["isin"] or _canonical_symbol_isin(symbol_df)
        inserts.append(_record(record))

    amount_fields = {
        "trade_date", "total_qty", "buy_avg", "batch_qty", "batch_price",
        "holding_status", "exit_qty", "exit_price",
    }
    updates: dict[str, dict[str, Any]] = {}
    for row_id, changes in plan["updates"].items():
        record = dict(changes)
        values = {**saved_records[row_id], **changes}
        if amount_fields & set(changes) and not (
            _is_exited_status(values["holding_status"])
            and None in (values["exit_qty"], values["exit_price"])
        ):
            calculated = _record(values)
            record.update(
                {
                    key: calculated[key]
                    for key in ("age_days", "invested", "ltp", "present_value", "pnl")
                    if calculated.get(key) is not None
                }
            )
        updates[row_id] = record
    fully_exited = write_breakdown_rows(
        ltp_by_symbol,
        inserts=inserts,
        updates=updates,
        deletes=plan["deletes"],
        recalculate=plan["recalculate"],
        before_df=saved_df,
    )

    if fully_exited or any(
        "holding_status" in changes
        and _is_exited_status(changes["holding_status"])
        != _is_exited_status(saved_records[row_id]["holding_status"])
        for row_id, changes in plan["updates"].items()
    ):
        try:
            sync_exited_holdings_index()
        except Exception as exc:
            return f"The Exited Holdings index could not be updated: {exc}"
    return None


def _batch_owners(editor_df: pd.DataFrame) -> dict[Any, Any]:
    """Return the summary each batch belongs to, as {batch index: summary index}.

    They match by symbol, else by ISIN, then by trade type. A stock bought again after a full exit
    has a summary per holding period: held batches go to a held one, others to the latest one
    begun by their date.
    """
    by_symbol: dict[str, list[tuple[Any, ...]]] = {}
    by_isin: dict[str, list[tuple[Any, ...]]] = {}
    is_summary = editor_df["Row Type"].eq("SUMMARY")
    for index, row in editor_df[is_summary].iterrows():
        start = pd.Timestamp.min if pd.isna(row["Date"]) else row["Date"]
        entry = (
            start, index, _is_exited_status(row["Status"]), _summary_type(row["Trade Type"])
        )
        by_symbol.setdefault(row["Symbol"], []).append(entry)
        if row["ISIN"]:
            by_isin.setdefault(row["ISIN"], []).append(entry)

    owners: dict[Any, Any] = {}
    for index, row in editor_df[~is_summary].iterrows():
        summaries = by_symbol.get(row["Symbol"]) or by_isin.get(row["ISIN"], [])
        if not summaries:
            continue
        is_held = not _is_exited_status(row["Status"])
        candidates = sorted(summaries, key=lambda entry: entry[0])
        if is_held:
            candidates = [entry for entry in candidates if not entry[2]] or candidates
        trade_type = _summary_type(row["Trade Type"])
        # A summary of another type is the last choice, for stocks saved with a single summary.
        for wanted in (trade_type, "", *(() if trade_type else (DEFAULT_TRADE_TYPE,))):
            same_type = [entry for entry in candidates if entry[3] == wanted]
            if same_type:
                candidates = same_type
                break
        begun = [entry for entry in candidates if pd.notna(row["Date"]) and entry[0] <= row["Date"]]
        if is_held and candidates[-1][2]:
            begun = candidates
        owners[index] = (begun[-1] if begun else candidates[0])[1]
    return owners


def _batch_owner_ids(df: pd.DataFrame) -> dict[str, str]:
    """Return {batch row ID: summary row ID} for rows as saved in the table."""
    if df is None or df.empty or not {"id", "row_type", "symbol"}.issubset(df.columns):
        return {}
    df = df.reset_index(drop=True)
    blank = pd.Series(index=df.index, dtype=object)
    owners = _batch_owners(
        pd.DataFrame(
            {
                "Row Type": df["row_type"].astype(str).str.upper().str.strip(),
                "Symbol": df["symbol"].apply(_normalized_symbol_value),
                "ISIN": df.get("isin", blank).apply(_normalized_symbol_value),
                "Date": pd.to_datetime(df.get("trade_date", blank), errors="coerce"),
                "Status": df.get("holding_status", blank),
                "Trade Type": df.get("trade_type", blank),
            }
        )
    )
    return {
        _breakdown_row_key(df.at[batch, "id"]): _breakdown_row_key(df.at[summary, "id"])
        for batch, summary in owners.items()
    }


def _summary_batches_mask(editor_df: pd.DataFrame, summary: pd.Series) -> pd.Series:
    """Mark the batches that belong to a summary row of the table."""
    owners = _batch_owners(editor_df)
    return pd.Series(
        [owners.get(index) == summary.name and index in owners for index in editor_df.index],
        index=editor_df.index,
        dtype=bool,
    )


def apply_breakdown_row_edit(
    original_df: pd.DataFrame, row_id: str | None, values: dict[str, Any]
) -> pd.DataFrame:
    """Return the table with one row changed, or added when row_id is None."""
    if row_id is None:
        return pd.concat([original_df, pd.DataFrame([values])], ignore_index=True)
    edited_df = original_df.copy()
    is_row = edited_df[BREAKDOWN_EDITOR_ID_COLUMN].eq(row_id)
    row = edited_df[is_row].iloc[0]
    if row["Row Type"] == "SUMMARY" and "Symbol" in values:
        # A renamed summary takes its batches with it.
        is_batch = _summary_batches_mask(edited_df, row) & edited_df["Symbol"].eq(row["Symbol"])
        edited_df.loc[is_batch, "Symbol"] = values["Symbol"]
    for column, value in values.items():
        if BREAKDOWN_EDITOR_FIELDS[column][1] == "date":
            value = pd.to_datetime(value)
        edited_df.loc[is_row, column] = value
    return edited_df


def delete_breakdown_row(original_df: pd.DataFrame, row_id: str) -> pd.DataFrame:
    """Return the table without a row; deleting a summary also deletes its batches."""
    is_deleted = original_df[BREAKDOWN_EDITOR_ID_COLUMN].eq(row_id)
    row = original_df[is_deleted].iloc[0]
    if row["Row Type"] == "SUMMARY":
        is_deleted = is_deleted | _summary_batches_mask(original_df, row)
    return original_df[~is_deleted]


def _typed_breakdown_rows(editor_df: pd.DataFrame) -> pd.DataFrame:
    """Give every column the type its grid column expects."""
    typed_df = editor_df.copy()
    for column in typed_df.columns:
        kind = BREAKDOWN_EDITOR_FIELDS.get(column, ("", ""))[1]
        if kind == "date":
            typed_df[column] = pd.to_datetime(typed_df[column])
        elif kind in {"integer", "number"} or column in {"Invested", "LTP", "Present", "P&L", "P&L %"}:
            typed_df[column] = pd.to_numeric(typed_df[column]).astype(float)
        elif column == BREAKDOWN_EDITOR_ID_COLUMN:
            values = typed_df[column].astype(object)
            typed_df[column] = values.where(values.notna(), None)
        else:
            typed_df[column] = typed_df[column].fillna("").astype(str)
    return typed_df


def collect_breakdown_row_edits(
    original_df: pd.DataFrame, edited_df: pd.DataFrame
) -> dict[str, dict[str, Any]]:
    """Return the changed cells of an edited grid by row ID."""
    originals = {record["id"]: record for record in _breakdown_editor_records(original_df)}
    changes: dict[str, dict[str, Any]] = {}
    for (_, row), record in zip(edited_df.iterrows(), _breakdown_editor_records(edited_df)):
        values = {
            column: row[column]
            for column, (field, _) in BREAKDOWN_EDITOR_FIELDS.items()
            if record[field] != originals[record["id"]][field]
        }
        if values:
            changes[record["id"]] = values
    return changes


def restore_breakdown_row_edits(
    original_df: pd.DataFrame, changes: dict[str, dict[str, Any]]
) -> pd.DataFrame:
    """Put unsaved edits back into freshly loaded rows, so saving one row keeps the others."""
    restored_df = original_df.copy()
    row_ids = restored_df[BREAKDOWN_EDITOR_ID_COLUMN]
    for row_id, values in changes.items():
        for column, value in values.items():
            restored_df.loc[row_ids.eq(row_id), column] = value
    return _typed_breakdown_rows(restored_df)


def group_breakdown_rows(
    original_df: pd.DataFrame,
) -> list[tuple[str, pd.DataFrame, pd.DataFrame]]:
    """Split the rows into (symbol, summary, batches) per holding, with exited ones last."""
    groups: list[tuple[str, pd.DataFrame, pd.DataFrame]] = []
    is_summary = original_df["Row Type"].eq("SUMMARY")
    owners = pd.Series(_batch_owners(original_df), dtype=object).reindex(original_df.index)
    for index, summary in original_df[is_summary].iterrows():
        groups.append(
            (summary["Symbol"], original_df.loc[[index]], original_df[owners.eq(index)])
        )
    for symbol, batches in original_df[~is_summary & owners.isna()].groupby("Symbol", sort=False):
        groups.append((symbol, original_df.iloc[:0], batches))
    return sorted(
        groups,
        key=lambda group: (
            all(_is_exited_status(status) for status in pd.concat(group[1:])["Status"]),
            group[0],
            *(_summary_type(value) for value in group[1]["Trade Type"]),
        ),
    )


def _toggle_breakdown_editor() -> None:
    st.session_state[BREAKDOWN_EDITOR_VISIBLE_KEY] = not st.session_state.get(
        BREAKDOWN_EDITOR_VISIBLE_KEY, False
    )
    _reload_breakdown_editor()


def _reload_breakdown_editor() -> None:
    """Read the table again, as it may have been changed in Supabase."""
    st.session_state[BREAKDOWN_EDITOR_EDITS_KEY] = {}
    st.session_state[BREAKDOWN_EDITOR_RELOAD_KEY] = True
    _set_breakdown_editor_action()


def _set_breakdown_editor_action(mode: str | None = None, target: str | None = None) -> None:
    st.session_state[BREAKDOWN_EDITOR_ACTION_KEY] = (mode, target)


def _save_breakdown_changes(
    original_df: pd.DataFrame,
    plan: dict[str, Any],
    ltp_by_symbol: dict[str, float],
    symbol: str,
    unsaved_changes: dict[str, dict[str, Any]],
) -> None:
    """Save a stock's planned changes; unsaved_changes are edits to keep in its card."""
    try:
        warning = save_breakdown_edits(original_df, plan, ltp_by_symbol)
        names = ", ".join(sorted(plan["symbols"]))
        result = ("warning", f"Saved {names}. {warning}") if warning else ("success", f"Saved {names}.")
        _set_breakdown_editor_action()
    except Exception as exc:
        result = ("error", f"Could not save {symbol}. Check the reloaded rows. {exc}")
    try:
        if result[0] == "error":
            _load_holdings_breakdown_state()
        else:
            _refresh_holdings_breakdown_state_for_symbols(sorted(plan["symbols"]))
    except Exception as exc:
        result = ("warning", f"{result[1]} The breakdown could not be reloaded: {exc}")
    st.session_state.setdefault(BREAKDOWN_EDITOR_EDITS_KEY, {})[symbol] = unsaved_changes
    st.session_state[BREAKDOWN_EDITOR_MESSAGE_KEY] = (symbol, *result)
    st.rerun()


def plan_symbol_save(
    original_df: pd.DataFrame,
    changes: dict[str, dict[str, Any]],
    symbol: str,
    symbol_df: pd.DataFrame,
    today_order_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Plan one save for all of a stock's edited rows.

    It also corrects summaries that don't match their batches. symbol_df has the stock's rows as
    saved.
    """
    if not any({"Symbol", "ISIN"} & set(values) for values in changes.values()):
        # Other stocks only matter when a row moves to another symbol or ISIN.
        isins = set(original_df.loc[original_df["Symbol"].eq(symbol), "ISIN"]) - {""}
        original_df = original_df[
            original_df["Symbol"].eq(symbol) | original_df["ISIN"].isin(isins)
        ].reset_index(drop=True)
    edited_df = original_df
    row_types = original_df.set_index(BREAKDOWN_EDITOR_ID_COLUMN)["Row Type"]
    # Renaming a summary renames its batches, so a batch's own edits go last.
    for row_id in sorted(changes, key=lambda row_id: row_types[row_id] != "SUMMARY"):
        edited_df = apply_breakdown_row_edit(edited_df, row_id, changes[row_id])
    plan = plan_breakdown_edits(original_df, edited_df, today_order_ids)
    if symbol_df.empty:
        return plan
    if not _summary_matches_batches(symbol_df):
        plan["recalculate"].add(symbol)
        plan["symbols"].add(symbol)
    return plan


def _breakdown_grid(
    rows_df: pd.DataFrame, *, key: str, is_summary: bool, locked: tuple[str, ...] = ()
) -> pd.DataFrame:
    """Show rows as an editable grid whose rows line up with the icons beside it."""
    text, number, day = (
        st.column_config.TextColumn, st.column_config.NumberColumn, st.column_config.DateColumn
    )
    signature = hashlib.sha1(
        rows_df.drop(columns=BREAKDOWN_EDITOR_CALCULATED_COLUMNS).to_csv(index=False).encode("utf-8")
    ).hexdigest()[:10]
    return st.data_editor(
        rows_df.style.map(
            lambda value: f"color: {_pnl_color(value)}; font-weight: 600", subset=["P&L", "P&L %"]
        ),
        width="stretch",
        height=38 + BREAKDOWN_EDITOR_ROW_HEIGHT * len(rows_df),
        row_height=BREAKDOWN_EDITOR_ROW_HEIGHT,
        hide_index=True,
        num_rows="fixed",
        column_order=(
            BREAKDOWN_EDITOR_SUMMARY_COLUMNS if is_summary else BREAKDOWN_EDITOR_BATCH_COLUMNS
        ),
        disabled=[*BREAKDOWN_EDITOR_CALCULATED_COLUMNS, *locked],
        column_config={
            "Date": day("Date"),
            "Exit Date": day("Exit Date"),
            "Trade Type": text("Trade Type", help="CNC, MTF, BONUS or your own text. Blank is saved as CNC."),
            "Status": text(
                "Status", help="Type any text. Exited means sold; anything else counts as held."
            ),
            **{
                column: number("Qty" if column == "Total Qty" else column, format="%d", step=1)
                for column in ("Total Qty", "Batch Qty", "Exit Qty")
            },
            **{
                column: number(column, format="%.2f")
                for column in (
                    "Buy Avg", "Batch Price", "Exit Price", "Invested", "LTP", "Present", "P&L",
                )
            },
            "P&L %": number("P&L %", format="%.2f%%"),
        },
        key=f"breakdown_grid_{key}_{signature}",
    )


def _breakdown_icon_button(icon: str, label: str, key: str, **options: Any) -> bool:
    return st.button("", icon=f":material/{icon}:", help=label, key=key, width="content", **options)


def _render_breakdown_symbol(
    original_df: pd.DataFrame,
    symbol: str,
    groups: list[tuple[pd.DataFrame, pd.DataFrame]],
    symbol_df: pd.DataFrame,
    blanks_df: pd.DataFrame,
    today_order_ids: set[str],
    ltp_by_symbol: dict[str, float],
) -> None:
    """Show all of a stock's summaries and batches with one save for every edit."""
    kept_changes = st.session_state.get(BREAKDOWN_EDITOR_EDITS_KEY, {}).get(symbol, {})
    mode, target = st.session_state.get(BREAKDOWN_EDITOR_ACTION_KEY, (None, None))
    changes: dict[str, dict[str, Any]] = {}
    for summary_df, batches_df in groups:
        group_df = pd.concat([summary_df, batches_df])
        group_id = group_df.iloc[0][BREAKDOWN_EDITOR_ID_COLUMN]
        is_exited = all(_is_exited_status(status) for status in group_df["Status"])
        if len(groups) > 1:
            trade_type = _trade_type(summary_df.iloc[0]["Trade Type"]) if len(summary_df) else ""
            st.markdown(f"**{trade_type or 'No trade type'}{' — Exited' if is_exited else ''}**")
        for name, rows_df in (("summary", summary_df), ("batches", batches_df)):
            if rows_df.empty:
                st.info(f"No {name} row found." if name == "summary" else "No batch rows found.")
                continue
            is_calculated = name == "summary" and len(batches_df) > 0
            grid_col, action_col = st.columns(BREAKDOWN_EDITOR_LAYOUT)
            with grid_col:
                edited_df = _breakdown_grid(
                    restore_breakdown_row_edits(rows_df, kept_changes),
                    key=f"{group_id}_{name}",
                    is_summary=name == "summary",
                    # These are calculated from the batches when there are any.
                    locked=("Total Qty", "Buy Avg") if is_calculated else (),
                )
            changes.update(collect_breakdown_row_edits(rows_df, edited_df))
            with action_col:
                st.html('<div style="height:28px"></div>')
                for row_id in rows_df[BREAKDOWN_EDITOR_ID_COLUMN]:
                    _breakdown_icon_button(
                        "delete",
                        "Delete row",
                        f"breakdown_row_delete_{row_id}",
                        on_click=_set_breakdown_editor_action,
                        args=("delete", row_id),
                    )
        if target == group_id and mode in {"add", "exit"}:
            continue  # Its form is shown below, once every edit is known.
        with st.container(horizontal=True, gap="small"):
            st.button(
                "Add batch",
                icon=":material/add:",
                key=f"breakdown_row_add_{group_id}",
                on_click=_set_breakdown_editor_action,
                args=("add", group_id),
            )
            if len(batches_df) and not all(
                _is_exited_status(status) for status in batches_df["Status"]
            ):
                st.button(
                    "Exit shares",
                    icon=":material/logout:",
                    key=f"breakdown_row_exit_{group_id}",
                    on_click=_set_breakdown_editor_action,
                    args=("exit", group_id),
                )

    for summary_df, batches_df in groups:
        group_df = pd.concat([summary_df, batches_df])
        group_id = group_df.iloc[0][BREAKDOWN_EDITOR_ID_COLUMN]
        if mode == "add" and target == group_id:
            _render_new_breakdown_batch(
                original_df, symbol, group_id, today_order_ids, ltp_by_symbol, changes
            )
        elif mode == "exit" and target == group_id:
            _render_exit_breakdown_shares(symbol, group_id, batches_df, ltp_by_symbol, changes)
        elif mode == "delete":
            for _, row in group_df[group_df[BREAKDOWN_EDITOR_ID_COLUMN].eq(target)].iterrows():
                _render_breakdown_row_delete(
                    original_df, row, today_order_ids, ltp_by_symbol, symbol, changes
                )

    for note in dict.fromkeys(blanks_df["Note"]):
        if note and not note.startswith("Already sold"):
            st.info(note)
    summary_note = _summary_update_note(symbol, symbol_df)
    if summary_note:
        st.info(summary_note)
    plan = plan_symbol_save(original_df, changes, symbol, symbol_df, today_order_ids)
    if changes:
        for error in plan["errors"]:
            st.error(error)
    if st.button(
        f"Save {symbol}",
        type="primary",
        icon=":material/save:",
        key=f"breakdown_symbol_save_{symbol}",
        disabled=bool(plan["errors"]) or not (plan["updates"] or plan["recalculate"]),
    ):
        _save_breakdown_changes(original_df, plan, ltp_by_symbol, symbol, {})


def _render_exit_breakdown_shares(
    symbol: str,
    group_id: str,
    batches_df: pd.DataFrame,
    ltp_by_symbol: dict[str, float],
    changes: dict[str, dict[str, Any]],
) -> None:
    """Sell shares of one trade type from the oldest batches."""
    held_df = batches_df[~batches_df["Status"].apply(_is_exited_status)]
    is_mtf = held_df["Trade Type"].apply(_sells_as_mtf)
    held = {
        name: int(held_df.loc[rows, "Batch Qty"].sum())
        for name, rows in ((DEFAULT_TRADE_TYPE, ~is_mtf), ("MTF", is_mtf))
        if rows.any()
    }
    st.markdown("**Exit shares**, oldest batch first")
    st.caption("Today's Kite sells are saved by Fetch Holdings, so don't enter them here too.")
    columns = st.columns([1.4, 1, 1, 1, 2])
    trade_type = columns[0].selectbox(
        "Trade Type",
        list(held),
        format_func=lambda name: f"{name} ({held[name]} held)",
        key=f"breakdown_exit_type_{group_id}",
    )
    quantity = columns[1].number_input(
        "Exit Qty", min_value=0, step=1, key=f"breakdown_exit_qty_{group_id}"
    )
    price = columns[2].number_input(
        "Exit Price", min_value=0.0, format="%.2f", key=f"breakdown_exit_price_{group_id}"
    )
    exit_date = columns[3].date_input(
        "Exit Date", max_value=date.today(), key=f"breakdown_exit_date_{group_id}"
    )
    with st.container(horizontal=True, gap="small"):
        confirmed = st.button("Save exit", type="primary", key=f"breakdown_exit_save_{group_id}")
        st.button(
            "Cancel", key=f"breakdown_exit_cancel_{group_id}", on_click=_set_breakdown_editor_action
        )
    if not confirmed:
        return
    if not 0 < quantity <= held[trade_type]:
        st.error(f"Enter an Exit Qty between 1 and {held[trade_type]}.")
        return
    if price <= 0:
        st.error("Enter an Exit Price.")
        return
    try:
        sold = exit_breakdown_shares(
            symbol,
            int(quantity),
            exit_date=exit_date,
            exit_price=price,
            trade_type=trade_type,
            source_order_id=None,
            ltp_by_symbol=ltp_by_symbol,
            row_ids=set(held_df[BREAKDOWN_EDITOR_ID_COLUMN]),
        )
        result = (
            ("success", f"Saved the exit of {sold} {symbol} share(s).")
            if sold
            else ("error", f"{symbol} no longer has {quantity} {trade_type} share(s). Nothing was saved.")
        )
        _set_breakdown_editor_action()
    except Exception as exc:
        result = ("error", f"Could not finish saving the exit. Check the reloaded rows. {exc}")
    try:
        _refresh_holdings_breakdown_state_for_symbols([symbol])
    except Exception as exc:
        result = ("warning", f"{result[1]} The breakdown could not be reloaded: {exc}")
    st.session_state.setdefault(BREAKDOWN_EDITOR_EDITS_KEY, {})[symbol] = changes
    st.session_state[BREAKDOWN_EDITOR_MESSAGE_KEY] = (symbol, *result)
    st.rerun()


def _render_breakdown_row_delete(
    original_df: pd.DataFrame,
    row: pd.Series,
    today_order_ids: set[str],
    ltp_by_symbol: dict[str, float],
    symbol: str,
    changes: dict[str, dict[str, Any]],
) -> None:
    row_id = row[BREAKDOWN_EDITOR_ID_COLUMN]
    remaining_df = delete_breakdown_row(original_df, row_id)
    batch_count = len(original_df) - len(remaining_df) - 1
    plan = plan_breakdown_edits(original_df, remaining_df, today_order_ids)
    if plan["errors"]:
        for error in plan["errors"]:
            st.error(error)
    elif row["Row Type"] == "SUMMARY":
        st.warning(
            f"Delete {row['Symbol']} and its {batch_count} batch row(s)? This can't be undone."
        )
    else:
        batch_date = "no date" if pd.isna(row["Date"]) else row["Date"].date().isoformat()
        st.warning(f"Delete the {row['Symbol']} batch of {batch_date}? This can't be undone.")
    with st.container(horizontal=True, gap="small"):
        confirmed = st.button(
            "Delete",
            type="primary",
            key=f"breakdown_row_confirm_{row_id}",
            disabled=bool(plan["errors"]),
        )
        st.button(
            "Cancel", key=f"breakdown_row_keep_{row_id}", on_click=_set_breakdown_editor_action
        )
    if confirmed:
        unsaved = {key: values for key, values in changes.items() if key != row_id}
        _save_breakdown_changes(original_df, plan, ltp_by_symbol, symbol, unsaved)


def _render_new_breakdown_batch(
    original_df: pd.DataFrame,
    symbol: str,
    group_id: str,
    today_order_ids: set[str],
    ltp_by_symbol: dict[str, float],
    changes: dict[str, dict[str, Any]],
) -> None:
    stock = original_df[original_df[BREAKDOWN_EDITOR_ID_COLUMN].eq(group_id)].iloc[0]
    blank_df = _typed_breakdown_rows(
        pd.DataFrame(
            [
                {
                    "Row Type": "BATCH",
                    "Symbol": symbol,
                    "Sector": stock["Sector"],
                    "ISIN": stock["ISIN"],
                    "Trade Type": _summary_type(stock["Trade Type"]) or DEFAULT_TRADE_TYPE,
                    "Status": HELD_STATUS,
                }
            ],
            columns=original_df.columns,
        )
    )
    st.markdown("**New batch**")
    grid_col, action_col = st.columns(BREAKDOWN_EDITOR_LAYOUT)
    with grid_col:
        new_df = _breakdown_grid(blank_df, key=f"{group_id}_new", is_summary=False)
    with action_col:
        st.html('<div style="height:28px"></div>')
        with st.container(horizontal=True, gap="small"):
            save_clicked = _breakdown_icon_button(
                "save", "Save new batch", f"breakdown_row_save_new_{group_id}"
            )
            _breakdown_icon_button(
                "close",
                "Cancel",
                f"breakdown_row_cancel_new_{group_id}",
                on_click=_set_breakdown_editor_action,
            )
    if not save_clicked:
        return
    values = new_df.iloc[0][list(BREAKDOWN_EDITOR_FIELDS)].to_dict()
    plan = plan_breakdown_edits(
        original_df, apply_breakdown_row_edit(original_df, None, values), today_order_ids
    )
    for error in plan["errors"]:
        st.error(error)
    if not plan["errors"]:
        _save_breakdown_changes(original_df, plan, ltp_by_symbol, symbol, changes)


@st.fragment
def render_breakdown_editor(
    breakdown_df: pd.DataFrame,
    orders: list[dict[str, Any]],
    ltp_by_symbol: dict[str, float],
    holdings_df: pd.DataFrame | None = None,
) -> None:
    """Review and edit every breakdown row, one card and one save per stock.

    Edits rerun only this part of the page, and stocks are paged to keep it quick.
    """
    is_visible = st.session_state.get(BREAKDOWN_EDITOR_VISIBLE_KEY, False)
    with st.container(horizontal=True, gap="small"):
        st.button(
            "Hide all breakdown holdings" if is_visible else "Show all breakdown holdings",
            key="holdings_breakdown_editor_toggle",
            on_click=_toggle_breakdown_editor,
        )
        if is_visible:
            st.button(
                "Reload",
                icon=":material/refresh:",
                help="Read the latest rows from Supabase. Unsaved edits are lost.",
                key="holdings_breakdown_editor_reload_button",
                on_click=_reload_breakdown_editor,
            )
    if st.session_state.pop(BREAKDOWN_EDITOR_RELOAD_KEY, False) and is_visible:
        try:
            with st.spinner("Loading the breakdown..."):
                _load_holdings_breakdown_state()
        except Exception as exc:
            st.warning(f"Could not reload the breakdown, so earlier rows are shown: {exc}")
        else:
            st.rerun()
    # Shown on the saved stock's card, or here when that card is gone.
    message = st.session_state.pop(BREAKDOWN_EDITOR_MESSAGE_KEY, None)
    if not is_visible:
        return
    original_df = build_breakdown_editor_rows(breakdown_df, ltp_by_symbol)
    if original_df.empty:
        st.info("No holdings breakdown found in Supabase.")
        return

    symbol_keys = breakdown_df["symbol"].apply(_normalized_symbol_value)

    def _saved_rows(symbols: list[str]) -> pd.DataFrame:
        return breakdown_df[symbol_keys.isin(symbols) & breakdown_df["id"].notna()]

    def _blanks(symbols: list[str]) -> pd.DataFrame:
        blanks_df = plan_breakdown_blanks(
            _saved_rows(symbols), holdings_df if holdings_df is not None else pd.DataFrame()
        )
        if holdings_df is None:
            # Without Kite's quantities there is nothing to compare MTF shares with.
            blanks_df.loc[blanks_df["Note"].str.contains("Kite"), "Note"] = ""
        return blanks_df

    groups_by_symbol: dict[str, list[tuple[pd.DataFrame, pd.DataFrame]]] = {}
    for symbol, summary_df, batches_df in group_breakdown_rows(original_df):
        groups_by_symbol.setdefault(symbol, []).append((summary_df, batches_df))
    search_col, page_col, filter_col = st.columns([2, 1, 4], vertical_alignment="bottom")
    search = search_col.text_input("Find symbol", key="holdings_breakdown_editor_search")
    symbols = [symbol for symbol in groups_by_symbol if search.strip().upper() in symbol]
    if filter_col.toggle(
        "Only stocks needing attention",
        key="holdings_breakdown_editor_attention",
        help="Blank trade type or status, or a summary that doesn't match its batches.",
    ):
        blank_symbols = set(_blanks(symbols)["Symbol"])
        symbols = [
            symbol
            for symbol in symbols
            if symbol in blank_symbols or _summary_update_note(symbol, _saved_rows([symbol]))
        ]
        filter_col.caption(f"{len(symbols)} stock(s) need attention.")
    page_count = max(math.ceil(len(symbols) / BREAKDOWN_EDITOR_PAGE_SIZE), 1)
    page_key = "holdings_breakdown_editor_page"
    if st.session_state.get(page_key, 1) > page_count:
        st.session_state[page_key] = page_count
    page = page_col.number_input(f"Page (of {page_count})", 1, page_count, key=page_key)
    st.caption(
        "Double-click a cell to edit it, then press the stock's Save button. "
        "Save your changes before you move to another page."
    )
    start = (page - 1) * BREAKDOWN_EDITOR_PAGE_SIZE
    shown_symbols = symbols[start : start + BREAKDOWN_EDITOR_PAGE_SIZE]
    if not shown_symbols:
        st.info("No matching stock found.")
    message_area = st.container()
    today_order_ids = {event["order_id"] for event in _today_holdings_order_events(orders)}
    blanks_df = _blanks(shown_symbols)
    for symbol in shown_symbols:
        groups = groups_by_symbol[symbol]
        types = dict.fromkeys(
            _trade_type(value) for summary_df, _ in groups for value in summary_df["Trade Type"]
        )
        is_exited = all(
            _is_exited_status(status)
            for group in groups
            for status in pd.concat(group)["Status"]
        )
        title = " — ".join(
            filter(None, (symbol, ", ".join(filter(None, types)), "Exited" if is_exited else ""))
        )
        with st.expander(title, expanded=True):
            if message and message[0] == symbol:
                getattr(st, message[1])(message[2])
                message = None
            _render_breakdown_symbol(
                original_df,
                symbol,
                groups,
                _saved_rows([symbol]),
                blanks_df[blanks_df["Symbol"].eq(symbol)],
                today_order_ids,
                ltp_by_symbol,
            )
    if message:
        getattr(message_area, message[1])(message[2])


def is_holdings_order(order: dict[str, Any]) -> bool:
    """Return True for completed CNC/MTF equity orders, which are the ones that change holdings."""
    return (
        str(order.get("status") or "").upper().strip() == "COMPLETE"
        and str(order.get("product") or "").upper().strip() in HOLDING_ORDER_PRODUCTS
        and str(order.get("exchange") or "").upper().strip() in HOLDING_ORDER_EXCHANGES
    )


def _today_holdings_order_events(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return today's valid holdings orders, oldest first and without duplicates."""
    events: dict[str, dict[str, Any]] = {}
    for order in orders:
        order_id = str(order.get("order_id") or "").strip()
        symbol = _normalized_symbol_value(order.get("tradingsymbol"))
        side = str(order.get("transaction_type") or "").upper().strip()
        quantity = _record_integer_value(order.get("filled_quantity"))
        price = _record_numeric_value(order.get("average_price"))
        trade_date = _parse_trade_date(order.get("order_timestamp"))
        if (
            not is_holdings_order(order)
            or not order_id
            or not symbol
            or side not in {"BUY", "SELL"}
            or not quantity
            or quantity < 0
            or price is None
            or trade_date != date.today()
        ):
            continue
        events[order_id] = {
            "order_id": order_id,
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "price": price,
            "date": trade_date,
            "timestamp": str(order.get("order_timestamp") or ""),
            "trade_type": _trade_type(order.get("product")),
        }
    return sorted(events.values(), key=lambda event: (event["timestamp"], event["order_id"]))


def update_holdings_breakdown_from_orders(
    orders: list[dict[str, Any]],
    ltp_by_symbol: dict[str, float] | None = None,
) -> tuple[list[str], list[str]]:
    """Save today's buys and fully matched FIFO sells; return changed symbols and notices."""
    ltp_by_symbol = ltp_by_symbol or {}
    affected_symbols: set[str] = set()
    blocked_symbols: set[str] = set()
    notices: list[str] = []

    for event in _today_holdings_order_events(orders):
        symbol, side, order_id = event["symbol"], event["side"], event["order_id"]
        if symbol in blocked_symbols:
            notices.append(
                f"{symbol}: {side.lower()} order {order_id} is waiting for an earlier order."
            )
            continue
        try:
            symbol_df = load_holdings_breakdown_for_symbols([symbol])
            if side == "BUY":
                if _order_source_applied_quantity(symbol_df, order_id, "BUY") > 0:
                    if not _summary_matches_batches(symbol_df):
                        # Finish a save that stopped before the summary was written.
                        affected_symbols.add(symbol)
                        write_breakdown_rows(
                            ltp_by_symbol,
                            recalculate={symbol},
                            # Today's batches are new, so they never reopen an exited summary.
                            before_df=symbol_df[
                                symbol_df["row_type"].astype(str).str.upper().str.strip().eq("SUMMARY")
                                | symbol_df["trade_date"].apply(_parse_trade_date).ne(event["date"])
                            ],
                        )
                    continue
                if any(
                    _is_for_summary(event, summary) for summary in _unbatched_summaries(symbol_df)
                ):
                    blocked_symbols.add(symbol)
                    notices.append(
                        f"{symbol}: buy order {order_id} was not saved because the existing "
                        "holding has no batches. Add its batches first."
                    )
                    continue
                entry = {
                    "Symbol": symbol,
                    "Qty": event["quantity"],
                    "Price": event["price"],
                    "Date": event["date"],
                    "Exit?": False,
                    "Trade Type": event["trade_type"],
                    "Source Order ID": order_id,
                }
                affected_symbols.add(symbol)
                _insert_added_breakdown_entries(pd.DataFrame([entry]), ltp_by_symbol)
                continue

            remaining = event["quantity"] - _order_source_applied_quantity(
                symbol_df, order_id, "SELL"
            )
            if remaining <= 0:
                if not _summary_matches_batches(symbol_df):
                    affected_symbols.add(symbol)
                    write_breakdown_rows(ltp_by_symbol, recalculate={symbol})
                continue
            available = sum(
                quantity
                for _, quantity in _fifo_exit_allocations(
                    [row for _, row in symbol_df.iterrows()], remaining, event["trade_type"]
                )
            )
            if available < remaining:
                blocked_symbols.add(symbol)
                notices.append(
                    f"{symbol}: sell order {order_id} needs review because the breakdown has "
                    f"{available} of the {remaining} {event['trade_type']} share(s) sold."
                )
                continue
            affected_symbols.add(symbol)
            exit_breakdown_shares(
                symbol,
                remaining,
                trade_type=event["trade_type"],
                exit_date=event["date"],
                exit_price=event["price"],
                source_order_id=order_id,
                ltp_by_symbol=ltp_by_symbol,
            )
        except Exception as exc:
            blocked_symbols.add(symbol)
            notices.append(f"{symbol}: {side.lower()} order {order_id} could not be saved: {exc}")

    return sorted(affected_symbols), notices


def order_breakdown_status(order: dict[str, Any], holdings_breakdown_df: pd.DataFrame) -> str:
    """Describe whether an order is reflected in the breakdown."""
    if not is_holdings_order(order):
        return "Not a holding"
    side = str(order.get("transaction_type") or "").upper().strip()
    applied = _order_source_applied_quantity(
        holdings_breakdown_df, str(order.get("order_id") or "").strip(), side
    )
    quantity = _record_integer_value(order.get("filled_quantity")) or 0
    if side == "BUY":
        # Later sells reduce the bought batch, so finding the order is enough.
        return "Saved" if applied else "Needs review"
    return "Saved" if quantity and applied >= quantity else "Needs review"


def _row_sold_quantity(row: pd.Series, order_id: str) -> int:
    """Return how many of a batch's shares were sold by the given order."""
    quantities = _source_order_quantities(row.get(ORDER_SOURCE_COLUMN))
    if str(row.get("row_type") or "").upper().strip() != "BATCH" or order_id not in quantities:
        return 0
    sold_quantity = quantities[order_id]
    if sold_quantity is not None:
        return sold_quantity
    # Exits saved before quantities were stored with the order ID.
    return (
        max(_int_input_value(row.get("exit_qty")), 0)
        if _is_exited_status(row.get("holding_status"))
        else 0
    )


def _order_source_applied_quantity(
    holdings_df: pd.DataFrame,
    order_id: str,
    transaction_type: str,
) -> int:
    applied_quantity = 0
    for _, row in holdings_df.iterrows():
        if order_id not in _source_order_ids(row.get(ORDER_SOURCE_COLUMN)):
            continue
        if str(row.get("row_type") or "").upper().strip() != "BATCH":
            continue
        if transaction_type == "BUY":
            applied_quantity += max(_int_input_value(row.get("batch_qty")), 0)
        else:
            applied_quantity += _row_sold_quantity(row, order_id)
    return applied_quantity


def build_holdings_breakdown_order_suggestions(
    orders: list[dict[str, Any]],
    holdings_breakdown_df: pd.DataFrame,
) -> pd.DataFrame:
    suggestions: list[dict[str, Any]] = []
    seen_order_ids: set[str] = set()
    today = date.today()

    for order in orders:
        if not is_holdings_order(order):
            continue
        if str(order.get("transaction_type") or "").upper().strip() != "SELL":
            continue

        order_id = str(order.get("order_id") or "").strip()
        symbol = _normalized_symbol_value(order.get("tradingsymbol"))
        quantity = _record_integer_value(order.get("filled_quantity"))
        price = _record_numeric_value(order.get("average_price"))
        trade_date = _parse_trade_date(order.get("order_timestamp"))
        timestamp = str(order.get("order_timestamp") or "")
        if (
            not order_id
            or order_id in seen_order_ids
            or not symbol
            or quantity is None
            or quantity <= 0
            or price is None
            or trade_date != today
        ):
            continue
        seen_order_ids.add(order_id)

        applied_quantity = _order_source_applied_quantity(
            holdings_breakdown_df,
            order_id,
            "SELL",
        )
        remaining_quantity = max(quantity - applied_quantity, 0)
        if remaining_quantity <= 0:
            continue

        symbol_rows = (
            holdings_breakdown_df[
                holdings_breakdown_df["symbol"].apply(_normalized_symbol_value).eq(symbol)
            ]
            if not holdings_breakdown_df.empty and "symbol" in holdings_breakdown_df.columns
            else pd.DataFrame()
        )
        allocations = _fifo_exit_allocations(
            [row for _, row in symbol_rows.iterrows()],
            remaining_quantity,
            order.get("product"),
        )
        allocated_quantity = 0
        for batch, exit_quantity in allocations:
            allocated_quantity += exit_quantity
            suggestions.append(
                {
                    "Symbol": symbol,
                    "Sector": batch.get("sector"),
                    "Date": _parse_trade_date(batch.get("trade_date")) or trade_date,
                    "Qty": _int_input_value(batch.get("batch_qty")),
                    "Price": _record_numeric_value(batch.get("batch_price")),
                    "Trade Type": _trade_type(order.get("product")),
                    "Exit?": True,
                    "Exit Date": trade_date,
                    "Exit Qty": exit_quantity,
                    "Exit Price": price,
                    "Source Order ID": order_id,
                    BREAKDOWN_SUGGESTION_COLUMN: "Sell order — FIFO batch match",
                    BREAKDOWN_ORDER_QTY_COLUMN: quantity,
                    BREAKDOWN_ORDER_TIMESTAMP_COLUMN: timestamp,
                    BREAKDOWN_BATCH_ID_COLUMN: str(_row_id(batch)),
                }
            )

        unresolved_quantity = remaining_quantity - allocated_quantity
        if unresolved_quantity > 0:
            suggestions.append(
                {
                    "Symbol": symbol,
                    "Date": trade_date,
                    "Qty": None,
                    "Price": None,
                    "Trade Type": _trade_type(order.get("product")),
                    "Exit?": True,
                    "Exit Date": trade_date,
                    "Exit Qty": unresolved_quantity,
                    "Exit Price": price,
                    "Source Order ID": order_id,
                    BREAKDOWN_SUGGESTION_COLUMN: (
                        f"Unmatched {_trade_type(order.get('product'))} sell — add the missing batch "
                        "or correct a batch's trade type"
                    ),
                    BREAKDOWN_ORDER_QTY_COLUMN: quantity,
                    BREAKDOWN_ORDER_TIMESTAMP_COLUMN: timestamp,
                    BREAKDOWN_BATCH_ID_COLUMN: None,
                }
            )

    return pd.DataFrame(suggestions)


def _breakdown_identity_maps(
    holdings_df: pd.DataFrame,
    breakdown_df: pd.DataFrame,
) -> tuple[dict[str, str], dict[str, str]]:
    symbol_to_isin: dict[str, str] = {}
    symbol_to_sector: dict[str, str] = {}

    for frame, symbol_column in (
        (holdings_df, "tradingsymbol"),
        (breakdown_df, "symbol"),
    ):
        if frame.empty or symbol_column not in frame.columns:
            continue
        for _, row in frame.iterrows():
            symbol = _normalized_symbol_value(row.get(symbol_column))
            isin = _normalized_symbol_value(row.get("isin"))
            sector = str(row.get("sector") or "").strip()
            if symbol and isin:
                symbol_to_isin.setdefault(symbol, isin)
            if symbol and sector:
                symbol_to_sector.setdefault(symbol, sector)

    return symbol_to_isin, symbol_to_sector


def _breakdown_identity_key(
    symbol: Any,
    isin: Any,
    symbol_to_isin: dict[str, str],
) -> str:
    symbol_key = _normalized_symbol_value(symbol)
    isin_key = _normalized_symbol_value(isin) or symbol_to_isin.get(symbol_key, "")
    if isin_key:
        return f"ISIN:{isin_key}"
    return f"SYMBOL:{symbol_key}" if symbol_key else ""


def _compare_breakdown_quantities(
    holdings_df: pd.DataFrame,
    holdings_breakdown_df: pd.DataFrame,
    sell_order_suggestions: pd.DataFrame | None = None,
    orders: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compare breakdown and Kite quantities for every stock, allowing for today's trades."""
    sell_order_suggestions = (
        sell_order_suggestions if sell_order_suggestions is not None else pd.DataFrame()
    )
    symbol_to_isin, symbol_to_sector = _breakdown_identity_maps(
        holdings_df,
        holdings_breakdown_df,
    )
    actual_by_identity: dict[str, int] = {}
    # None marks a Kite holding whose average price is unknown.
    kite_invested: dict[str, float | None] = {}
    holding_by_identity: dict[str, dict[str, Any]] = {}
    for _, holding in holdings_df.iterrows():
        symbol = _normalized_symbol_value(holding.get("tradingsymbol"))
        identity = _breakdown_identity_key(symbol, holding.get("isin"), symbol_to_isin)
        quantity = _record_integer_value(holding.get("quantity"))
        t1_quantity = _record_integer_value(holding.get("t1_quantity")) or 0
        mtf_value = holding.get("mtf") if isinstance(holding.get("mtf"), dict) else {}
        mtf_quantity = _record_integer_value(mtf_value.get("quantity")) or 0
        if not identity or (quantity is None and t1_quantity == 0 and mtf_quantity == 0):
            continue
        delivery_quantity = (quantity or 0) + t1_quantity
        actual_by_identity[identity] = (
            actual_by_identity.get(identity, 0) + max(delivery_quantity + mtf_quantity, 0)
        )
        average_price = _record_numeric_value(holding.get("average_price")) or 0
        mtf_price = _record_numeric_value(mtf_value.get("average_price")) or average_price
        invested = kite_invested.get(identity, 0.0)
        if (delivery_quantity and average_price <= 0) or (mtf_quantity and mtf_price <= 0):
            invested = None
        if invested is not None:
            invested += delivery_quantity * average_price + mtf_quantity * mtf_price
        kite_invested[identity] = invested
        holding_by_identity[identity] = holding.to_dict()

    active_df = _active_breakdown_df(holdings_breakdown_df)
    batch_quantities: dict[str, int] = {}
    summary_quantities: dict[str, int] = {}
    summary_invested: dict[str, float] = {}
    active_batches_by_identity: dict[str, list[pd.Series]] = {}
    for _, row in active_df.iterrows():
        identity = _breakdown_identity_key(row.get("symbol"), row.get("isin"), symbol_to_isin)
        if not identity:
            continue
        row_type = str(row.get("row_type") or "").upper().strip()
        if row_type == "BATCH":
            quantity = _active_batch_exit_qty(row)
            if quantity <= 0:
                continue
            batch_quantities[identity] = batch_quantities.get(identity, 0) + quantity
            active_batches_by_identity.setdefault(identity, []).append(row)
        elif row_type == "SUMMARY":
            # A stock has one held summary per trade type.
            quantity = max(_int_input_value(row.get("total_qty")), 0)
            summary_quantities[identity] = summary_quantities.get(identity, 0) + quantity
            summary_invested[identity] = summary_invested.get(
                identity, 0.0
            ) + quantity * _float_input_value(row.get("buy_avg"))

    table_by_identity = {
        identity: quantity
        for identity, quantity in summary_quantities.items()
    }
    table_by_identity.update(batch_quantities)

    order_sell_quantity: dict[str, int] = {}
    planned_batch_exit_qty: dict[str, int] = {}
    if not sell_order_suggestions.empty:
        for _, row in sell_order_suggestions.iterrows():
            symbol = _normalized_symbol_value(row.get("Symbol"))
            identity = _breakdown_identity_key(
                symbol,
                symbol_to_isin.get(symbol),
                symbol_to_isin,
            )
            quantity = _record_integer_value(row.get("Exit Qty")) or 0
            if identity and quantity > 0:
                order_sell_quantity[identity] = (
                    order_sell_quantity.get(identity, 0) + quantity
                )
            batch_id = str(row.get(BREAKDOWN_BATCH_ID_COLUMN) or "").strip()
            if batch_id and quantity > 0:
                planned_batch_exit_qty[batch_id] = (
                    planned_batch_exit_qty.get(batch_id, 0) + quantity
                )

    bought_today: dict[str, int] = {}
    sold_today: dict[str, int] = {}
    unsaved_buys: dict[str, int] = {}
    order_symbols: dict[str, str] = {}
    for event in _today_holdings_order_events(orders or []):
        identity = _breakdown_identity_key(event["symbol"], None, symbol_to_isin)
        order_symbols[identity] = event["symbol"]
        traded = bought_today if event["side"] == "BUY" else sold_today
        traded[identity] = traded.get(identity, 0) + event["quantity"]
        if event["side"] == "BUY" and not _order_source_applied_quantity(
            holdings_breakdown_df, event["order_id"], "BUY"
        ):
            unsaved_buys[identity] = unsaved_buys.get(identity, 0) + event["quantity"]

    breakdown_symbols: dict[str, str] = {}
    for _, row in active_df.iterrows():
        breakdown_symbols.setdefault(
            _breakdown_identity_key(row.get("symbol"), row.get("isin"), symbol_to_isin),
            _normalized_symbol_value(row.get("symbol")),
        )

    comparisons: list[dict[str, Any]] = []
    for identity in sorted(set(actual_by_identity) | set(table_by_identity) | set(order_symbols)):
        holding = holding_by_identity.get(identity, {})
        symbol = (
            _normalized_symbol_value(holding.get("tradingsymbol"))
            or breakdown_symbols.get(identity, "")
            or order_symbols.get(identity, "")
        )
        if not symbol:
            continue

        table_quantity = table_by_identity.get(identity, 0)
        actual_quantity = actual_by_identity.get(identity, 0)
        bought = bought_today.get(identity, 0)
        sold = sold_today.get(identity, 0)
        unsaved_quantity = unsaved_buys.get(identity, 0) - order_sell_quantity.get(identity, 0)
        expected_quantity = max(table_quantity + unsaved_quantity, 0)
        # Kite may not have moved today's trades into holdings yet, so accept either state.
        settled_quantity = min(
            (
                actual_quantity,
                actual_quantity + bought,
                actual_quantity - sold,
                actual_quantity + bought - sold,
            ),
            key=lambda quantity: abs(quantity - expected_quantity),
        )
        batches = active_batches_by_identity.get(identity, [])
        comparisons.append(
            {
                "symbol": symbol,
                "sector": symbol_to_sector.get(symbol, ""),
                "holding": holding,
                "batches": batches,
                "planned_batch_exit_qty": planned_batch_exit_qty,
                "table_quantity": table_quantity,
                "actual_quantity": actual_quantity,
                "bought": bought,
                "sold": sold,
                "has_unsaved_order": bool(
                    unsaved_buys.get(identity) or order_sell_quantity.get(identity)
                ),
                "summary_differs": bool(batches)
                and summary_quantities.get(identity, 0) != table_quantity,
                "difference": settled_quantity - expected_quantity,
                "kite_invested": kite_invested.get(identity),
                "table_invested": (
                    sum(
                        _active_batch_exit_qty(row) * _float_input_value(row.get("batch_price"))
                        for row in batches
                    )
                    if batches
                    else summary_invested.get(identity, 0.0)
                ),
            }
        )
    return comparisons


def build_holdings_comparison(
    holdings_df: pd.DataFrame,
    holdings_breakdown_df: pd.DataFrame,
    orders: list[dict[str, Any]] | None = None,
    sell_order_suggestions: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return one row per stock with its breakdown and Kite quantities, differences first."""
    rows: list[dict[str, Any]] = []
    for item in _compare_breakdown_quantities(
        holdings_df, holdings_breakdown_df, sell_order_suggestions, orders
    ):
        difference = item["difference"]
        traded_today = bool(item["bought"] or item["sold"])
        if not (item["table_quantity"] or item["actual_quantity"] or traded_today):
            continue
        if item["has_unsaved_order"]:
            status = "Today's order needs review"
            difference = item["actual_quantity"] - item["table_quantity"]
        elif difference:
            status = f"Kite has {abs(difference)} {'more' if difference > 0 else 'fewer'}"
            if traded_today:
                status += "; traded today, check again tomorrow"
        elif item["summary_differs"]:
            status = "Summary differs from batches"
        elif item["actual_quantity"] != item["table_quantity"]:
            status = "Matches after today's trades"
        else:
            status = "Matches"
        rows.append(
            {
                "Symbol": item["symbol"],
                "Breakdown Qty": item["table_quantity"],
                "Kite Qty": item["actual_quantity"],
                "Bought Today": item["bought"],
                "Sold Today": item["sold"],
                "Difference": difference,
                "Status": status,
            }
        )
    columns = [
        "Symbol", "Breakdown Qty", "Kite Qty", "Bought Today",
        "Sold Today", "Difference", "Status",
    ]
    comparison_df = pd.DataFrame(rows, columns=columns)
    if comparison_df.empty:
        return comparison_df
    return (
        comparison_df.assign(_matches=comparison_df["Status"].str.startswith("Matches"))
        .sort_values(["_matches", "Symbol"], kind="stable")
        .drop(columns="_matches")
        .reset_index(drop=True)
    )


def _missing_shares_price(item: dict[str, Any]) -> float | None:
    """Work out the price of shares missing from the breakdown from Kite's invested amount."""
    if item["kite_invested"] is None:
        return None
    missing_invested = item["kite_invested"] - item["table_invested"]
    # Kite rounds its average price, so ignore up to one paisa a share.
    if abs(missing_invested) <= 0.01 * item["actual_quantity"]:
        return 0.0
    if missing_invested < 0:
        return None
    return round(missing_invested / item["difference"], 2)


def build_holdings_breakdown_reconciliation_suggestions(
    holdings_df: pd.DataFrame,
    holdings_breakdown_df: pd.DataFrame,
    sell_order_suggestions: pd.DataFrame | None = None,
    orders: list[dict[str, Any]] | None = None,
) -> pd.DataFrame:
    if holdings_df is None:
        return pd.DataFrame()

    suggestions: list[dict[str, Any]] = []
    for item in _compare_breakdown_quantities(
        holdings_df, holdings_breakdown_df, sell_order_suggestions, orders
    ):
        symbol = item["symbol"]
        difference = item["difference"]
        # Today's trades can still be settling in Kite, so wait before suggesting a correction.
        if difference == 0 or item["bought"] or item["sold"]:
            continue

        if difference > 0:
            holding = item["holding"]
            delivery_qty = (_record_integer_value(holding.get("quantity")) or 0) + (
                _record_integer_value(holding.get("t1_quantity")) or 0
            )
            price = _missing_shares_price(item)
            if price is None:
                price_note = "enter the buy price"
            elif price == 0:
                price_note = "no added cost in Kite, so set Trade Type to BONUS if these are bonus shares"
            else:
                price_note = "price worked out from Kite's average, please verify"
            suggestions.append(
                {
                    "Symbol": symbol,
                    "Sector": item["sector"],
                    "Date": date.today(),
                    "Qty": difference,
                    "Price": price,
                    "Exit?": False,
                    "Trade Type": DEFAULT_TRADE_TYPE if delivery_qty else "MTF",
                    "Exit Date": None,
                    "Exit Qty": None,
                    "Exit Price": None,
                    "Source Order ID": "",
                    BREAKDOWN_SUGGESTION_COLUMN: (
                        f"Kite has {difference} more share(s); {price_note}"
                    ),
                    BREAKDOWN_ORDER_QTY_COLUMN: None,
                    BREAKDOWN_ORDER_TIMESTAMP_COLUMN: "",
                    BREAKDOWN_BATCH_ID_COLUMN: None,
                }
            )
            continue

        exit_quantity = -difference
        remaining_batch_rows: list[pd.Series] = []
        for batch in item["batches"]:
            batch_id = str(_row_id(batch) or "").strip()
            remaining_qty = max(
                _active_batch_exit_qty(batch) - item["planned_batch_exit_qty"].get(batch_id, 0),
                0,
            )
            if remaining_qty <= 0:
                continue
            remaining_batch = batch.copy()
            remaining_batch["batch_qty"] = remaining_qty
            remaining_batch_rows.append(remaining_batch)

        allocations = _fifo_exit_allocations(remaining_batch_rows, exit_quantity)
        allocated_quantity = 0
        for batch, allocated_qty in allocations:
            allocated_quantity += allocated_qty
            suggestions.append(
                {
                    "Symbol": symbol,
                    "Sector": batch.get("sector"),
                    "Date": _parse_trade_date(batch.get("trade_date")) or date.today(),
                    "Qty": _int_input_value(batch.get("batch_qty")),
                    "Price": _record_numeric_value(batch.get("batch_price")),
                    "Exit?": True,
                    "Exit Date": date.today(),
                    "Exit Qty": allocated_qty,
                    "Exit Price": None,
                    "Source Order ID": "",
                    BREAKDOWN_SUGGESTION_COLUMN: (
                        f"Kite has {exit_quantity} fewer share(s); enter exit price"
                    ),
                    BREAKDOWN_ORDER_QTY_COLUMN: None,
                    BREAKDOWN_ORDER_TIMESTAMP_COLUMN: "",
                    BREAKDOWN_BATCH_ID_COLUMN: str(_row_id(batch)),
                }
            )

        unresolved_quantity = exit_quantity - allocated_quantity
        if unresolved_quantity > 0:
            suggestions.append(
                {
                    "Symbol": symbol,
                    "Sector": item["sector"],
                    "Date": date.today(),
                    "Qty": None,
                    "Price": None,
                    "Exit?": True,
                    "Exit Date": date.today(),
                    "Exit Qty": unresolved_quantity,
                    "Exit Price": None,
                    "Source Order ID": "",
                    BREAKDOWN_SUGGESTION_COLUMN: (
                        f"Unmatched quantity reduction: {unresolved_quantity} share(s)"
                    ),
                    BREAKDOWN_ORDER_QTY_COLUMN: None,
                    BREAKDOWN_ORDER_TIMESTAMP_COLUMN: "",
                    BREAKDOWN_BATCH_ID_COLUMN: None,
                }
            )

    return pd.DataFrame(suggestions)


def plan_breakdown_summaries(
    symbol: str,
    symbol_df: pd.DataFrame,
    before_df: pd.DataFrame,
    ltp_by_symbol: dict[str, float],
) -> dict[str, Any]:
    """Work out a stock's summaries: one for each trade type it holds.

    symbol_df has the stock's current rows and before_df the rows before the change, which tell a
    new purchase from an undone exit. Exited summaries only change when their exit is undone.
    """
    plan: dict[str, Any] = {"inserts": [], "updates": {}, "deletes": [], "held": None}
    rows = _split_symbol_rows(symbol_df)
    exited_batches = rows["BATCH", True]
    if not (rows["BATCH", False] or exited_batches):
        return plan  # Summaries entered without batches keep their own quantity.

    def _key(row: pd.Series) -> str:
        return _breakdown_row_key(_row_id(row))

    held_summaries = list(rows["SUMMARY", False])
    summary_types = {_summary_type(row.get("trade_type")) for row in held_summaries}
    # Batches without a trade type go with the stock's only summary, else with CNC.
    blank_type = next(iter(summary_types)) if len(summary_types) == 1 else ""
    groups: dict[str, list[pd.Series]] = {}
    for row in rows["BATCH", False]:
        if _active_batch_exit_qty(row) > 0:
            group = _summary_type(row.get("trade_type")) or blank_type or DEFAULT_TRADE_TYPE
            groups.setdefault(group, []).append(row)
    group_names = sorted(groups, key=lambda name: (name != DEFAULT_TRADE_TYPE, name))

    owners_before = _batch_owner_ids(before_df)
    owned_before: dict[str, set[str]] = {}
    for batch_id, summary_id in owners_before.items():
        owned_before.setdefault(summary_id, set()).add(batch_id)
    current_types = {
        _key(row): _summary_type(row.get("trade_type")) for row in rows["BATCH", False]
    }
    exited_ids = {_key(row) for row in exited_batches}

    def _keeps_batches(summary: pd.Series) -> bool:
        return any(
            batch_id in exited_ids
            or current_types.get(batch_id) in ("", _summary_type(summary.get("trade_type")))
            for batch_id in owned_before.get(_key(summary), ())
        )

    matched: dict[str, list[pd.Series]] = {}
    free = held_summaries
    for name in group_names:
        matched[name] = [row for row in free if _summary_type(row.get("trade_type")) == name]
        free = [row for row in free if _summary_type(row.get("trade_type")) != name]
    # Next choices: a summary without a type, then one whose batches all changed type.
    for is_match in (
        lambda row: not _summary_type(row.get("trade_type")),
        lambda row: owned_before.get(_key(row)) and not _keeps_batches(row),
    ):
        for name in group_names:
            index = next((i for i, row in enumerate(free) if is_match(row)), None)
            if not matched[name] and index is not None:
                matched[name] = [free.pop(index)]
    for name in group_names:
        if not matched[name]:
            # An undone exit reopens its own summary; a new purchase gets a new one.
            owner_ids = {owners_before.get(_key(row)) for row in groups[name]}
            reopened = [
                row
                for row in rows["SUMMARY", True]
                if _key(row) in owner_ids and _summary_type(row.get("trade_type")) in ("", name)
            ]
            matched[name] = reopened[-1:]

    def _summary_record(
        name: str, batches: list[pd.Series], summary: pd.Series | None
    ) -> dict[str, Any]:
        source = batches[0] if summary is None else summary
        quantity, invested = _batch_totals(pd.DataFrame(batches))
        record = {
            "row_type": "SUMMARY",
            "symbol": source.get("symbol"),
            "isin": source.get("isin"),
            "total_qty": quantity,
            "buy_avg": invested / quantity if quantity else 0.0,
            "invested": invested,
            "ltp": _record_numeric_value(_lookup_ltp(ltp_by_symbol, symbol, source.get("ltp"))),
            "present_value": None,
            "pnl": None,
            "holding_status": (
                _held_status(None if summary is None else summary.get("holding_status"))
                if quantity
                else "Exited"
            ),
        }
        if record["ltp"] is not None:
            record["present_value"] = quantity * record["ltp"]
            record["pnl"] = record["present_value"] - invested
        # Leave the type alone while a batch has none, so nothing is guessed.
        if batches and all(_trade_type(row.get("trade_type")) for row in batches):
            record["trade_type"] = name
        dates = [
            batch_date
            for row in batches
            if (batch_date := _parse_trade_date(row.get("trade_date")))
        ]
        if summary is None:
            record["symbol"] = symbol
            record["trade_type"] = name
            record["sector"] = source.get("sector")
            record["trade_date"] = min(dates).isoformat() if dates else None
            record["age_days"] = _holding_age_days(record["trade_date"])
            return record
        if quantity and _is_exited_status(summary.get("holding_status")):
            record.update(exit_date=None, exit_qty=None, exit_price=None)
        summary_date = _parse_trade_date(summary.get("trade_date"))
        if rows["SUMMARY", True] and dates and summary_date and min(dates) < summary_date:
            # The date tells which batches belong to which of the stock's summaries.
            record["trade_date"] = min(dates).isoformat()
        return record

    for name in group_names:
        for summary in matched[name]:
            plan["updates"][_row_id(summary)] = _summary_record(name, groups[name], summary)
        if not matched[name]:
            plan["inserts"].append(_summary_record(name, groups[name], None))
    held = sum(_active_batch_exit_qty(row) for batches in groups.values() for row in batches)
    for summary in free:
        if not owned_before.get(_key(summary)):
            held += max(_int_input_value(summary.get("total_qty")), 0)  # Entered without batches.
        elif _keeps_batches(summary):
            plan["updates"][_row_id(summary)] = _summary_record("", [], summary)
        else:
            plan["deletes"].append(_row_id(summary))  # Its batches moved to another trade type.
    plan["held"] = held
    return plan


def _recalculate_or_create_holdings_summary(
    symbol: str,
    ltp_by_symbol: dict[str, float],
    before_df: pd.DataFrame | None = None,
) -> int | None:
    """Save a stock's summaries from its batches and return the quantity held, if known."""
    symbol_df = load_holdings_breakdown_for_symbols([symbol])
    if symbol_df.empty or "row_type" not in symbol_df.columns:
        return None
    plan = plan_breakdown_summaries(
        symbol, symbol_df, symbol_df if before_df is None else before_df, ltp_by_symbol
    )
    for record in plan["inserts"]:
        insert_holdings_breakdown_row(_with_breakdown_defaults(record))
    for row_id, record in plan["updates"].items():
        update_holdings_breakdown_row(row_id, record)
    for row_id in plan["deletes"]:
        delete_holdings_breakdown_row(row_id)
    return plan["held"]


def exit_breakdown_shares(
    symbol: str,
    quantity: int,
    *,
    exit_date: date,
    exit_price: float,
    trade_type: str | None,
    source_order_id: str | None,
    ltp_by_symbol: dict[str, float],
    row_ids: set[str] | None = None,
) -> int:
    """Sell from the oldest held batches of a trade type; save nothing if there are too few.

    row_ids limits the sale to those batches.
    """
    symbol_df = load_holdings_breakdown_for_symbols([symbol])
    if symbol_df.empty or "row_type" not in symbol_df.columns:
        return 0
    allocations = _fifo_exit_allocations(
        [
            row
            for _, row in symbol_df.iterrows()
            if row_ids is None or _breakdown_row_key(_row_id(row)) in row_ids
        ],
        quantity,
        trade_type,
    )
    if quantity <= 0 or sum(allocated for _, allocated in allocations) < quantity:
        return 0
    _save_batch_exits(
        symbol,
        allocations,
        exit_date=exit_date,
        exit_price=exit_price,
        ltp_by_symbol=ltp_by_symbol,
        source_order_id=source_order_id,
        before_df=symbol_df,
    )
    return quantity


def _save_holdings_breakdown_entries(
    entries_df: pd.DataFrame,
    ltp_by_symbol: dict[str, float],
) -> list[str]:
    if entries_df.empty:
        return []

    if BREAKDOWN_SUGGESTION_COLUMN not in entries_df.columns:
        return _insert_added_breakdown_entries(entries_df, ltp_by_symbol)

    suggestion_text = entries_df[BREAKDOWN_SUGGESTION_COLUMN].fillna("").astype(str).str.strip()
    is_suggested = suggestion_text.ne("")
    is_exit = entries_df.get("Exit?", pd.Series(False, index=entries_df.index)).fillna(False).astype(bool)
    buy_entries = entries_df[~is_exit]
    suggested_sells = entries_df[is_exit & is_suggested]
    manual_sells = entries_df[is_exit & ~is_suggested]

    for _, row in suggested_sells.iterrows():
        if _record_integer_value(row.get("Exit Qty")) is None:
            continue
        if _parse_trade_date(row.get("Exit Date")) is None:
            raise ValueError("Suggested sell entries require an Exit Date.")
        if _record_numeric_value(row.get("Exit Price")) is None:
            raise ValueError(
                f"{row.get('Symbol')}: enter an Exit Price before saving this sell suggestion."
            )

    affected_symbols = set(_insert_added_breakdown_entries(buy_entries, ltp_by_symbol))
    warnings: list[str] = []

    order_sells = suggested_sells[
        suggested_sells.get(
            "Source Order ID",
            pd.Series("", index=suggested_sells.index),
        ).fillna("").astype(str).str.strip().ne("")
    ]
    manual_suggested_sells = suggested_sells.drop(order_sells.index)
    order_groups = []
    if not order_sells.empty:
        for order_id, rows in order_sells.groupby("Source Order ID", sort=False):
            timestamp = str(rows.iloc[0].get(BREAKDOWN_ORDER_TIMESTAMP_COLUMN) or "")
            order_groups.append((timestamp, str(order_id).strip(), rows))
    for _, order_id, rows in sorted(order_groups, key=lambda group: (group[0], group[1])):
        symbol = _normalized_symbol_value(rows.iloc[0].get("Symbol"))
        if not symbol:
            continue
        existing_df = load_holdings_breakdown_for_symbols([symbol])
        applied_quantity = _order_source_applied_quantity(existing_df, order_id, "SELL")
        order_quantity = _record_integer_value(
            rows.iloc[0].get(BREAKDOWN_ORDER_QTY_COLUMN)
        )
        remaining_order_quantity = (
            max(order_quantity - applied_quantity, 0)
            if order_quantity is not None
            else sum(_record_integer_value(value) or 0 for value in rows["Exit Qty"])
        )
        requested_quantity = min(
            sum(_record_integer_value(value) or 0 for value in rows["Exit Qty"]),
            remaining_order_quantity,
        )
        if requested_quantity <= 0:
            continue
        allocated_quantity = exit_breakdown_shares(
            symbol,
            requested_quantity,
            exit_date=_parse_trade_date(rows.iloc[0].get("Exit Date")) or date.today(),
            exit_price=_record_numeric_value(rows.iloc[0].get("Exit Price")) or 0,
            trade_type=_trade_type(rows.iloc[0].get("Trade Type")),
            source_order_id=order_id,
            ltp_by_symbol=ltp_by_symbol,
        )
        if allocated_quantity:
            affected_symbols.add(symbol)
        if allocated_quantity < requested_quantity:
            warnings.append(
                f"{symbol}: sell order {order_id} was not saved because there are fewer than "
                f"{requested_quantity} matching share(s) of its trade type. Add the missing batch "
                "or correct a batch's trade type, then save again."
            )

    for _, row in manual_suggested_sells.iterrows():
        symbol = _normalized_symbol_value(row.get("Symbol"))
        quantity = _record_integer_value(row.get("Exit Qty"))
        if not symbol or quantity is None or quantity <= 0:
            continue
        allocated_quantity = exit_breakdown_shares(
            symbol,
            quantity,
            exit_date=_parse_trade_date(row.get("Exit Date")) or date.today(),
            exit_price=_record_numeric_value(row.get("Exit Price")) or 0,
            trade_type=_trade_type(row.get("Trade Type")),
            source_order_id=None,
            ltp_by_symbol=ltp_by_symbol,
        )
        if allocated_quantity:
            affected_symbols.add(symbol)
        if allocated_quantity < quantity:
            warnings.append(
                f"{symbol}: nothing was saved because there are fewer than {quantity} matching "
                "share(s) of that trade type."
            )

    if not manual_sells.empty:
        affected_symbols.update(
            _insert_added_breakdown_entries(manual_sells, ltp_by_symbol)
        )

    st.session_state[ORDER_SYNC_SKIPPED_SELLS_STATE_KEY] = warnings
    return sorted(affected_symbols)


def _batch_display_df(batch_df: pd.DataFrame) -> pd.DataFrame:
    batch_columns = ["trade_date", "batch_qty", "batch_price", "present_value"]
    batch_columns.extend(["batch_pnl", "batch_pnl_pct", "present_age"])
    display_batch_df = batch_df[[column for column in batch_columns if column in batch_df.columns]]
    return display_batch_df.rename(
        columns={
            "trade_date": "Date",
            "batch_qty": "Batch Qty",
            "batch_price": "Batch Price",
            "exit_qty": "Exit Qty",
            "exit_date": "Exit Date",
            "exit_price": "Exit Price",
            "present_value": "Present",
            "batch_pnl": "Batch P&L",
            "batch_pnl_pct": "Batch P&L %",
            "present_age": "Present Age",
        }
    )


def _batch_column_config() -> dict[str, Any]:
    return {
        "Date": st.column_config.DateColumn("Date", width="small"),
        "Batch Qty": st.column_config.NumberColumn("Batch Qty", width="small", format="%d"),
        "Batch Price": st.column_config.NumberColumn("Batch Price", width="small", format="%.2f"),
        "Exit Qty": st.column_config.NumberColumn("Exit Qty", width="small", format="%d"),
        "Exit Date": st.column_config.DateColumn("Exit Date", width="small"),
        "Exit Price": st.column_config.NumberColumn("Exit Price", width="small", format="%.2f"),
        "Present": st.column_config.NumberColumn("Present", width="small", format="%.2f"),
        "Batch P&L": st.column_config.NumberColumn("Batch P&L", width="small", format="%.2f"),
        "Batch P&L %": st.column_config.NumberColumn("Batch P&L %", width="small", format="%.2f%%"),
        "Present Age": st.column_config.TextColumn("Present Age", width="medium"),
    }


def _active_breakdown_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "row_type" not in df.columns:
        return df

    row_type = df["row_type"].astype(str).str.upper().str.strip()
    exited_rows = df.get("holding_status", pd.Series(index=df.index, dtype=object)).apply(_is_exited_status)
    active_summary = row_type.eq("SUMMARY") & ~exited_rows
    if "total_qty" in df.columns:
        active_summary = active_summary & pd.to_numeric(df["total_qty"], errors="coerce").fillna(0).gt(0)

    symbol_keys = df["symbol"].astype(str).str.upper().str.strip()
    active_symbols = set(symbol_keys.loc[active_summary])
    matching_active_summary = symbol_keys.isin(active_symbols)
    if "isin" in df.columns:
        isin_keys = df["isin"].fillna("").astype(str).str.upper().str.strip()
        active_isins = set(isin_keys.loc[active_summary]) - {""}
        matching_active_summary = matching_active_summary | (
            isin_keys.isin(active_isins) & isin_keys.ne("")
        )

    active_batch = (
        row_type.eq("BATCH")
        & ~exited_rows
        & matching_active_summary
    )
    return df[active_summary | active_batch].copy()


def _exited_holdings_summary_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "row_type" not in df.columns:
        return pd.DataFrame()

    row_type = df["row_type"].astype(str).str.upper().str.strip()
    exit_qty = pd.to_numeric(df.get("_exited_summary_qty", pd.Series(index=df.index, dtype=float)), errors="coerce").fillna(0)
    exited_batches = df[row_type.eq("BATCH") & exit_qty.gt(0)].copy()

    summaries = df[row_type.eq("SUMMARY")].copy()
    sector_by_symbol = {}
    if "sector" in summaries.columns:
        sector_by_symbol = (
            summaries.assign(symbol_key=summaries["symbol"].astype(str).str.upper().str.strip())
            .dropna(subset=["symbol_key"])
            .drop_duplicates("symbol_key")
            .set_index("symbol_key")["sector"]
            .to_dict()
        )

    frames: list[pd.DataFrame] = []
    if not exited_batches.empty:
        symbol_key = exited_batches["symbol"].astype(str).str.upper().str.strip()
        batch_exit_qty = pd.to_numeric(exited_batches["_exited_summary_qty"], errors="coerce").fillna(0)
        entry_price = pd.to_numeric(exited_batches.get("batch_price", pd.Series(dtype=float)), errors="coerce")
        exit_price = pd.to_numeric(exited_batches.get("exit_price", pd.Series(dtype=float)), errors="coerce")
        invested = batch_exit_qty * entry_price
        exit_value = batch_exit_qty * exit_price
        pnl = exit_value - invested
        pnl_pct = pnl.where(invested.ne(0)) / invested * 100
        frames.append(pd.DataFrame({
            "Symbol": exited_batches["symbol"],
            "Sector": exited_batches.get("sector", symbol_key.map(sector_by_symbol)).fillna(symbol_key.map(sector_by_symbol)),
            "Trade Type": exited_batches.get("trade_type"),
            "Exit Qty": batch_exit_qty,
            "Entry Price": entry_price,
            "Exit Price": exit_price,
            "Invested": invested,
            "Exit Value": exit_value,
            "P&L": pnl,
            "P&L %": pnl_pct,
            "Exit Date": exited_batches.get("exit_date"),
        }))

    exited_batch_symbols = set(exited_batches.get("symbol", pd.Series(dtype=object)).astype(str).str.upper().str.strip())
    exited_summary_rows = summaries[
        summaries.get("holding_status", pd.Series(index=summaries.index, dtype=object)).apply(_is_exited_status)
        & (
            ~summaries["symbol"].astype(str).str.upper().str.strip().isin(exited_batch_symbols)
            # Exit details on the summary itself mean it was exited without batches.
            | pd.to_numeric(
                summaries.get("exit_qty", pd.Series(index=summaries.index, dtype=float)),
                errors="coerce",
            ).gt(0)
        )
    ].copy()
    if not exited_summary_rows.empty:
        summary_exit_qty = pd.to_numeric(
            exited_summary_rows.get("exit_qty", pd.Series(index=exited_summary_rows.index, dtype=float)),
            errors="coerce",
        ).fillna(0)
        entry_price = pd.to_numeric(
            exited_summary_rows.get("buy_avg", pd.Series(index=exited_summary_rows.index, dtype=float)),
            errors="coerce",
        )
        exit_price = pd.to_numeric(
            exited_summary_rows.get("exit_price", pd.Series(index=exited_summary_rows.index, dtype=float)),
            errors="coerce",
        )
        invested = summary_exit_qty * entry_price
        exit_value = summary_exit_qty * exit_price
        pnl = exit_value - invested
        pnl_pct = pnl.where(invested.ne(0)) / invested * 100
        frames.append(pd.DataFrame({
            "Symbol": exited_summary_rows["symbol"],
            "Sector": exited_summary_rows.get("sector"),
            "Trade Type": exited_summary_rows.get("trade_type"),
            "Exit Qty": summary_exit_qty,
            "Entry Price": entry_price,
            "Exit Price": exit_price,
            "Invested": invested,
            "Exit Value": exit_value,
            "P&L": pnl,
            "P&L %": pnl_pct,
            "Exit Date": exited_summary_rows.get("exit_date"),
        }))

    if not frames:
        return pd.DataFrame()
    exited_summary_df = pd.concat(frames, ignore_index=True)
    exited_summary_df["_symbol_key"] = exited_summary_df["Symbol"].astype(str).str.upper().str.strip()
    symbol_frames: list[pd.DataFrame] = []
    for _, symbol_df in exited_summary_df.sort_values("_symbol_key").groupby("_symbol_key", sort=True):
        symbol_df = symbol_df.drop(columns="_symbol_key")
        total_invested = pd.to_numeric(symbol_df["Invested"], errors="coerce").sum()
        total_exit_value = pd.to_numeric(symbol_df["Exit Value"], errors="coerce").sum()
        total_pnl = pd.to_numeric(symbol_df["P&L"], errors="coerce").sum()
        total_pnl_pct = total_pnl / total_invested * 100 if total_invested else None
        total_row = pd.DataFrame([{
            "Symbol": symbol_df.iloc[0]["Symbol"],
            "Sector": symbol_df.iloc[0]["Sector"],
            "Trade Type": "TOTAL",
            "Exit Qty": pd.to_numeric(symbol_df["Exit Qty"], errors="coerce").sum(),
            "Entry Price": None,
            "Exit Price": None,
            "Invested": total_invested,
            "Exit Value": total_exit_value,
            "P&L": total_pnl,
            "P&L %": total_pnl_pct,
            "Exit Date": None,
        }])
        symbol_frames.extend([symbol_df, total_row])

    return pd.concat(symbol_frames, ignore_index=True)


def display_exited_holdings_summary(df: pd.DataFrame, *, show_header: bool = True) -> None:
    exited_df = _exited_holdings_summary_df(df)
    if exited_df.empty:
        return

    if show_header:
        st.subheader("Exited Holdings Summary")

    exited_symbols = sorted(
        {
            str(symbol).upper().strip()
            for symbol in exited_df["Symbol"].dropna()
            if str(symbol).strip()
        }
    )
    if exited_symbols:
        st.markdown(f"**Symbols:** {', '.join(exited_symbols)}")

    st.dataframe(
        _style_pnl_columns(exited_df),
        width="stretch",
        height=_dataframe_height(len(exited_df), max_rows=12),
        hide_index=True,
        column_config={
            "Symbol": st.column_config.TextColumn("Symbol", width="small"),
            "Sector": st.column_config.TextColumn("Sector", width="medium"),
            "Trade Type": st.column_config.TextColumn("Trade Type", width="small"),
            "Exit Date": st.column_config.DateColumn("Exit Date", width="small"),
            "Exit Qty": st.column_config.NumberColumn("Exit Qty", width="small", format="%d"),
            "Entry Price": st.column_config.NumberColumn("Entry Price", width="small", format="%.2f"),
            "Exit Price": st.column_config.NumberColumn("Exit Price", width="small", format="%.2f"),
            "Invested": st.column_config.NumberColumn("Invested", width="small", format="%.2f"),
            "Exit Value": st.column_config.NumberColumn("Exit Value", width="small", format="%.2f"),
            "P&L": st.column_config.NumberColumn("P&L", width="small", format="%.2f"),
            "P&L %": st.column_config.NumberColumn("P&L %", width="small", format="%.2f%%"),
        },
    )


def _render_batch_actions(batches: list[pd.Series], *, key_prefix: str) -> None:
    #st.caption("Actions")
    for index, batch in enumerate(batches):
        row_id = _row_id(batch)
        if not _row_has_id(batch):
            st.write("-")
            continue
        row_key = f"{key_prefix}_batch_{row_id}_{index}"
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            if st.button(
                "",
                key=f"{row_key}_edit",
                icon=":material/edit:",
                help="Edit batch",
                width="content",
            ):
                st.session_state["holdings_breakdown_editor"] = {"mode": "edit_batch", "id": row_id}
            if st.button(
                "",
                key=f"{row_key}_exit",
                icon=":material/logout:",
                help="Exit batch",
                width="content",
            ):
                st.session_state["holdings_breakdown_editor"] = {"mode": "exit_batch", "id": row_id}


def _render_selected_batch_editor(
    batches: list[pd.Series],
    summary: pd.Series,
    *,
    key_prefix: str,
    ltp_by_symbol: dict[str, float],
) -> None:
    editor = st.session_state.get("holdings_breakdown_editor") or {}
    if editor.get("mode") not in {"edit_batch", "exit_batch"}:
        return

    selected_batch = next((batch for batch in batches if _row_id(batch) == editor.get("id")), None)
    if selected_batch is None:
        return

    row_id = _row_id(selected_batch)
    batch_key_prefix = f"{key_prefix}_batch_{row_id}"
    if editor.get("mode") == "edit_batch":
        _render_batch_form(selected_batch, key_prefix=batch_key_prefix, summary=summary, ltp_by_symbol=ltp_by_symbol)
    if editor.get("mode") == "exit_batch":
        _render_exit_form(
            [selected_batch],
            key_prefix=batch_key_prefix,
            summary=summary,
            ltp_by_symbol=ltp_by_symbol,
        )


def display_holdings_breakdown_preview(
    df: pd.DataFrame,
    *,
    enable_crud: bool = False,
    ltp_by_symbol: dict[str, float] | None = None,
) -> None:
    summary_batches: list[tuple[pd.Series, list[pd.Series]]] = []
    ltp_by_symbol = ltp_by_symbol or {}

    if enable_crud and "symbol" in df.columns:
        summary_rows = df[df["row_type"].astype(str).str.upper().eq("SUMMARY")]
        batch_rows = df[df["row_type"].astype(str).str.upper().eq("BATCH")]
        owners = _batch_owner_ids(df)
        for _, summary in summary_rows.iterrows():
            summary_id = _breakdown_row_key(_row_id(summary))
            batches = [
                row
                for _, row in batch_rows.iterrows()
                if owners.get(_breakdown_row_key(_row_id(row))) == summary_id
            ]
            summary_batches.append((summary, batches))
    else:
        current_summary: pd.Series | None = None
        current_batches: list[pd.Series] = []

        for _, row in df.iterrows():
            row_type = str(row.get("row_type") or "").upper()
            if row_type == "SUMMARY":
                if current_summary is not None:
                    summary_batches.append((current_summary, current_batches))
                current_summary = row
                current_batches = []
            elif row_type == "BATCH" and current_summary is not None:
                current_batches.append(row)

        if current_summary is not None:
            summary_batches.append((current_summary, current_batches))

    summary_batches = [
        (summary, sorted(batches, key=_batch_fifo_sort_key))
        for summary, batches in summary_batches
    ]
    summary_batches = sorted(
        summary_batches,
        key=lambda item: _is_exited_status(item[0].get("holding_status")),
    )

    if not summary_batches:
        st.dataframe(df, width="stretch")
        return

    for summary, batches in summary_batches:
        #_summary_expander_label(summary, len(batches))
        title = " — ".join(
            filter(None, (str(summary.get("symbol") or ""), _trade_type(summary.get("trade_type"))))
        )
        with st.expander(title or "-", expanded=True):
            summary_display_df = _summary_display_df(summary, show_metadata=not batches)
            if enable_crud and _row_has_id(summary):
                row_id = _row_id(summary)
                key_prefix = f"summary_{row_id}"
                summary_col, actions_col = st.columns([8, 1.2])
                with summary_col:
                    st.dataframe(
                        _style_pnl_columns(summary_display_df),
                        width="stretch",
                        height=_dataframe_height(len(summary_display_df)),
                        hide_index=True,
                        column_config=_summary_column_config(),
                    )
                with actions_col:
                    #st.caption("Actions")
                    action_cols = st.columns(3)
                    with action_cols[0]:
                        if st.button("", key=f"{key_prefix}_add_batch", icon=":material/add:", help="Add batch"):
                            st.session_state["holdings_breakdown_editor"] = {"mode": "add_batch", "id": row_id}
                    with action_cols[1]:
                        if st.button("", key=f"{key_prefix}_edit", icon=":material/edit:", help="Edit holding", width="content"):
                            st.session_state["holdings_breakdown_editor"] = {"mode": "edit_summary", "id": row_id}
                    with action_cols[2]:
                        if st.button("", key=f"{key_prefix}_exit", icon=":material/logout:", help="Exit holding", width="content"):
                            st.session_state["holdings_breakdown_editor"] = {"mode": "exit_summary", "id": row_id}

                editor = st.session_state.get("holdings_breakdown_editor") or {}
                if editor.get("id") == row_id and editor.get("mode") == "edit_summary":
                    _render_summary_form(summary, key_prefix=key_prefix, ltp_by_symbol=ltp_by_symbol)
                if editor.get("id") == row_id and editor.get("mode") == "add_batch":
                    _render_batch_form(None, key_prefix=key_prefix, summary=summary, ltp_by_symbol=ltp_by_symbol)
                if editor.get("id") == row_id and editor.get("mode") == "exit_summary":
                    rows = [summary] + [batch for batch in batches if _row_has_id(batch)]
                    _render_exit_form(rows, key_prefix=key_prefix, summary=summary, ltp_by_symbol=ltp_by_symbol)
            else:
                st.dataframe(
                    _style_pnl_columns(summary_display_df),
                    width="stretch",
                    height=_dataframe_height(len(summary_display_df)),#(numRows + 1) * 35 + 3
                    hide_index=True,
                    column_config=_summary_column_config(),
                )

            batch_df = pd.DataFrame(batches)
            if batch_df.empty:
                st.info("No batch rows found for this summary.")
                continue

            if enable_crud:
                table_col, actions_col = st.columns([8, 1.5])
                display_batch_df = _batch_display_df(batch_df)
                with table_col:
                    st.dataframe(
                        _style_pnl_columns(display_batch_df),
                        width="stretch",
                        height=_dataframe_height(len(display_batch_df)),
                        hide_index=True,
                        column_config=_batch_column_config(),
                    )
                with actions_col:
                    _render_batch_actions(batches, key_prefix=key_prefix)
                _render_selected_batch_editor(
                    batches,
                    summary,
                    key_prefix=key_prefix,
                    ltp_by_symbol=ltp_by_symbol,
                )
                continue

            display_batch_df = _batch_display_df(batch_df)
            st.dataframe(
                _style_pnl_columns(display_batch_df),
                width="stretch",
                height=_dataframe_height(len(display_batch_df)),#(numRows + 1) * 35 + 3
                hide_index=True,
                column_config=_batch_column_config(),
            )


def upsert_holdings_breakdown_in_supabase(
    df: pd.DataFrame, update_columns: set[str] | None = None
) -> list[str]:
    """Save an uploaded breakdown and return notices about the rows left out.

    Rows are matched by symbol, then status, then trade type: exited rows and batches of another
    trade type are never changed. Batches also need the same date and price.
    """
    existing_df = load_holdings_breakdown_from_supabase()
    notices: list[str] = []
    inserts: list[dict[str, Any]] = []
    updates: dict[Any, dict[str, Any]] = {}
    recalculate: set[str] = set()
    empty_df = pd.DataFrame()
    existing_by_symbol = (
        dict(list(existing_df.groupby(existing_df["symbol"].apply(_normalized_symbol_value))))
        if "symbol" in existing_df.columns
        else {}
    )

    def _batch_key(record: Any) -> tuple[Any, Any]:
        return _normalize_trade_date(record.get("trade_date")), _record_numeric_value(
            record.get("batch_price")
        )

    for symbol, uploaded_df in df.groupby(df["symbol"].apply(_normalized_symbol_value)):
        saved = _split_symbol_rows(existing_by_symbol.get(symbol, empty_df))
        uploaded = _split_symbol_rows(uploaded_df)
        uploaded_batches: dict[tuple[Any, ...], list[pd.Series]] = {}
        for row in uploaded["BATCH", False]:
            key = (*_batch_key(row), _trade_type(row.get("trade_type")))
            uploaded_batches.setdefault(key, []).append(row)

        used_ids: set[Any] = set()
        added: list[dict[str, Any]] = []
        file_isin = _canonical_symbol_isin(uploaded_df) or _canonical_symbol_isin(
            existing_by_symbol.get(symbol, empty_df)
        )
        # Rows with a trade type choose their batch before rows without one.
        for (trade_date, price, trade_type), rows in sorted(
            uploaded_batches.items(), key=lambda item: not item[0][2]
        ):
            label = f"{symbol} ({trade_date or 'no date'}, {price})"

            def _matches(row: pd.Series) -> bool:
                saved_type = _trade_type(row.get("trade_type"))
                return (
                    _batch_key(row) == (trade_date, price)
                    and _row_id(row) not in used_ids
                    and (not trade_type or not saved_type or saved_type == trade_type)
                )

            matches = [row for row in saved["BATCH", False] if _matches(row)]
            if len(matches) > len(rows):
                notices.append(
                    f"{label}: skipped, because {len(matches)} saved batches match it. "
                    "Edit them in the grid."
                )
                continue
            for row, match in zip(rows, matches):
                used_ids.add(_row_id(match))
                patch = _holdings_upload_patch(match.to_dict(), row.to_dict(), update_columns)
                if patch:
                    updates[_row_id(match)] = patch
                if {"batch_qty", "trade_type"} & set(patch):
                    recalculate.add(symbol)
            remaining = rows[len(matches):]
            exited = [row for row in saved["BATCH", True] if _matches(row)][: len(remaining)]
            if exited:
                used_ids.update(_row_id(row) for row in exited)
                notices.append(f"{label}: skipped, because this batch is already Exited.")
            for row in remaining[len(exited):]:
                quantity = _record_integer_value(row.get("batch_qty"))
                if not quantity or quantity < 0 or price is None or trade_date is None:
                    notices.append(f"{label}: skipped, because a new batch needs a date, quantity and price.")
                    continue
                record = _json_safe_record(row.to_dict())
                if update_columns is not None:
                    record = _filter_record_columns(record, update_columns | {"sector", "age_days"})
                record["isin"] = record.get("isin") or file_isin
                added.append(record)
        if added:
            recalculate.add(symbol)
            inserts += added
            missing = _missing_batches_errors(
                symbol, _unbatched_summaries(existing_by_symbol.get(symbol, empty_df)), added
            )
            if missing:
                raise ValueError(" ".join(missing) + " Nothing was uploaded.")

        free_summaries = list(saved["SUMMARY", False])
        has_batches = bool(added or saved["BATCH", False])
        for row in uploaded["SUMMARY", False]:
            label = " ".join(filter(None, (symbol, _trade_type(row.get("trade_type")))))
            index = next(
                (i for i, summary in enumerate(free_summaries) if _is_for_summary(row, summary)), None
            )
            if index is not None:
                summary = free_summaries.pop(index)
                patch = _holdings_upload_patch(summary.to_dict(), row.to_dict(), update_columns)
                if has_batches:
                    # These are calculated from the batches.
                    for field in (
                        "total_qty", "buy_avg", "invested", "present_value", "pnl", "trade_type",
                    ):
                        patch.pop(field, None)
                if patch:
                    updates[_row_id(summary)] = patch
            elif has_batches or uploaded["BATCH", False]:
                continue  # Its summary is calculated from the batches.
            elif saved["SUMMARY", True] and not saved["SUMMARY", False]:
                notices.append(f"{label}: its summary was skipped, because this holding is already Exited.")
            elif len(free_summaries) < len(saved["SUMMARY", False]) or not saved["SUMMARY", False]:
                record = _json_safe_record(row.to_dict())
                if update_columns is not None:
                    record = _filter_record_columns(record, update_columns | {"age_days"})
                inserts.append(record)
            else:
                notices.append(f"{label}: its summary was skipped. Add this trade type as a batch instead.")

    write_breakdown_rows(
        st.session_state.get("ltp_by_symbol", {}),
        inserts=inserts,
        updates=updates,
        recalculate=recalculate,
        before_df=existing_df,
    )
    return notices


def plan_breakdown_blanks(breakdown_df: pd.DataFrame, holdings_df: pd.DataFrame) -> pd.DataFrame:
    """List the rows with a blank trade type or status and the values to fill in.

    A blank trade type is left for review where the stock's MTF shares aren't accounted for.
    """
    columns = ["_row_id", "Symbol", "Row Type", "Date", "Qty", "Trade Type", "Status", "Note"]
    if breakdown_df.empty or not {"id", "symbol", "row_type"}.issubset(breakdown_df.columns):
        return pd.DataFrame(columns=columns)

    kite_mtf: dict[str, int] = {}
    for _, holding in holdings_df.iterrows():
        mtf = holding.get("mtf") if isinstance(holding.get("mtf"), dict) else {}
        quantity = _record_integer_value(mtf.get("quantity")) or 0
        for key in {
            _normalized_symbol_value(holding.get("tradingsymbol")),
            _normalized_symbol_value(holding.get("isin")),
        } - {""}:
            kite_mtf[key] = kite_mtf.get(key, 0) + quantity

    # Only stocks with a blank need a closer look.
    symbols = breakdown_df["symbol"].apply(_normalized_symbol_value)
    has_blank = pd.Series(False, index=breakdown_df.index)
    for field in ("trade_type", "holding_status"):
        values = breakdown_df.get(field, pd.Series(index=breakdown_df.index, dtype=object))
        has_blank |= values.apply(_trade_type).eq("")
    is_shown = symbols.isin(set(symbols[has_blank]))

    filled: list[dict[str, Any]] = []
    for symbol, symbol_df in breakdown_df[is_shown].groupby(symbols[is_shown], sort=True):
        rows = _split_symbol_rows(symbol_df)
        held_batches = rows["BATCH", False]
        isin = _normalized_symbol_value(_canonical_symbol_isin(symbol_df))
        mtf_in_kite = kite_mtf.get(symbol, kite_mtf.get(isin, 0))
        mtf_in_table = sum(
            _active_batch_exit_qty(row) for row in held_batches if _sells_as_mtf(row.get("trade_type"))
        )
        summary_is_mtf = any("MTF" in _trade_type(row.get("trade_type")) for row in rows["SUMMARY", False])
        review = ""
        if mtf_in_kite > mtf_in_table:
            review = f"Kite has {mtf_in_kite} MTF share(s), the breakdown {mtf_in_table}. Set the type in the grid."
        elif summary_is_mtf and not mtf_in_table:
            review = "The summary says MTF, but Kite shows no MTF shares. Set the type in the grid."

        owners = _batch_owner_ids(symbol_df)
        statuses = dict(zip(symbol_df["id"].map(_breakdown_row_key), _missing_statuses(symbol_df)))
        batch_types: dict[str, set[str]] = {}
        for (kind, exited), kind_rows in sorted(rows.items()):  # Batches come before summaries.
            for row in kind_rows:
                is_blank_type = not _trade_type(row.get("trade_type"))
                is_blank_status = not str(_json_safe_value(row.get("holding_status")) or "").strip()
                trade_type, status, note = "", "", ""
                quantity = _int_input_value(
                    row.get("exit_qty" if exited else "batch_qty") if kind == "BATCH" else row.get("total_qty")
                )
                if is_blank_type and not _is_option_row(row):
                    if kind == "BATCH" and _record_numeric_value(row.get("batch_price")) == 0:
                        trade_type = "BONUS"
                    elif exited:
                        trade_type, note = DEFAULT_TRADE_TYPE, "Already sold, so Kite can't confirm the type."
                    elif review:
                        note = review
                    elif kind == "SUMMARY" and held_batches:
                        types = batch_types.get(_breakdown_row_key(row.get("id")), set())
                        if "" not in types:
                            trade_type = min(
                                types or {DEFAULT_TRADE_TYPE},
                                key=lambda name: (name != DEFAULT_TRADE_TYPE, name),
                            )
                    else:
                        trade_type = DEFAULT_TRADE_TYPE
                if is_blank_status:
                    status = statuses.get(_breakdown_row_key(row.get("id")), "")
                    if not status:
                        problem = (
                            "It has exit details but no status. Set Exited, or clear the exit details."
                            if quantity > 0
                            else "No shares held, so check whether it is Exited."
                        )
                        note = f"{note} {problem}".strip()
                if kind == "BATCH" and not exited:
                    batch_types.setdefault(
                        owners.get(_breakdown_row_key(row.get("id")), ""), set()
                    ).add(_summary_type(trade_type or row.get("trade_type")))
                if trade_type or status or note:
                    filled.append(
                        {
                            "_row_id": row.get("id"),
                            "Symbol": symbol,
                            "Row Type": kind,
                            "Date": _normalize_trade_date(row.get("trade_date")) or "",
                            "Qty": quantity,
                            "Trade Type": trade_type,
                            "Status": status,
                            "Note": note,
                        }
                    )
    return pd.DataFrame(filled, columns=columns)


def _summary_update_note(symbol: str, symbol_df: pd.DataFrame) -> str:
    """Describe how a stock's summaries will change to match its batches; blank if they do."""
    if symbol_df.empty or _summary_matches_batches(symbol_df):
        return ""

    def _describe(records: list[Any]) -> str:
        return ", ".join(
            f"{_trade_type(record.get('trade_type')) or 'no type'} "
            f"{_int_input_value(record.get('total_qty'))} @ {_float_input_value(record.get('buy_avg')):.2f}"
            for record in records
        )

    plan = plan_breakdown_summaries(symbol, symbol_df, symbol_df, {})
    now = _describe(_split_symbol_rows(symbol_df)["SUMMARY", False]) or "none"
    after = _describe(
        [record for record in [*plan["updates"].values(), *plan["inserts"]] if record["total_qty"]]
    )
    return f"The summary doesn't match the batches. Now: {now}. After saving: {after or 'Exited'}."


def insert_holdings_breakdown_row(record: dict[str, Any]) -> None:
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = f"{supabase_url}/rest/v1/{encoded_table_name}"
    safe_record = _supabase_write_record(record)
    payload = json.dumps([safe_record], allow_nan=False).encode("utf-8")
    request = Request(endpoint, data=payload, headers=_supabase_headers(supabase_key, write=True), method="POST")
    try:
        with urlopen(request, timeout=60) as response:
            response.read()
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings insert failed - HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings insert failed: {exc.reason}") from exc


def update_holdings_breakdown_row(row_id: Any, record: dict[str, Any]) -> None:
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = f"{supabase_url}/rest/v1/{encoded_table_name}?id=eq.{quote(_breakdown_row_key(row_id), safe='')}"
    safe_record = _supabase_write_record(record)
    payload = json.dumps(safe_record, allow_nan=False).encode("utf-8")
    request = Request(endpoint, data=payload, headers=_supabase_headers(supabase_key, write=True), method="PATCH")
    try:
        with urlopen(request, timeout=60) as response:
            response.read()
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings update failed - HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings update failed: {exc.reason}") from exc


def delete_holdings_breakdown_row(row_id: Any) -> None:
    if row_id is None or pd.isna(row_id) or not str(row_id).strip():
        raise ValueError("A row ID is required to delete a breakdown row.")
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = f"{supabase_url}/rest/v1/{encoded_table_name}?id=eq.{quote(str(row_id), safe='')}"
    request = Request(endpoint, headers=_supabase_headers(supabase_key, write=True), method="DELETE")
    try:
        with urlopen(request, timeout=60) as response:
            response.read()
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings delete failed - HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings delete failed: {exc.reason}") from exc


def update_holdings_breakdown_rows_for_symbol(symbol: str, record: dict[str, Any]) -> None:
    symbol_key = str(symbol or "").upper().strip()
    if not symbol_key:
        raise ValueError("Symbol is required for holdings breakdown update.")

    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = f"{supabase_url}/rest/v1/{encoded_table_name}?symbol=eq.{quote(symbol_key, safe='')}"
    safe_record = _supabase_write_record(record)
    payload = json.dumps(safe_record, allow_nan=False).encode("utf-8")
    request = Request(endpoint, data=payload, headers=_supabase_headers(supabase_key, write=True), method="PATCH")
    try:
        with urlopen(request, timeout=60) as response:
            response.read()
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings symbol update failed - HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings symbol update failed: {exc.reason}") from exc


def propagate_existing_holdings_breakdown_isins() -> dict[str, int]:
    holdings_df = load_holdings_breakdown_from_supabase()
    if holdings_df.empty or "symbol" not in holdings_df.columns:
        return {"symbols_with_isin": 0, "symbols_updated": 0, "rows_updated": 0}

    symbols_with_isin = 0
    symbols_updated = 0
    rows_updated = 0
    symbol_keys = holdings_df["symbol"].astype(str).str.upper().str.strip()
    for symbol in sorted({value for value in symbol_keys if value}):
        symbol_df = holdings_df[symbol_keys.eq(symbol)].copy()
        canonical_isin = _canonical_symbol_isin(symbol_df)
        if not canonical_isin:
            continue

        symbols_with_isin += 1
        existing_isins = symbol_df.get("isin", pd.Series(index=symbol_df.index, dtype=object)).apply(
            lambda value: str(_json_safe_value(value) or "").upper().strip()
        )
        mismatched_rows = ~existing_isins.eq(canonical_isin)
        if not mismatched_rows.any():
            continue

        update_holdings_breakdown_rows_for_symbol(symbol, {"isin": canonical_isin})
        symbols_updated += 1
        rows_updated += int(mismatched_rows.sum())

    return {
        "symbols_with_isin": symbols_with_isin,
        "symbols_updated": symbols_updated,
        "rows_updated": rows_updated,
    }


def _prepare_holdings_breakdown_df(records: list[dict[str, Any]]) -> pd.DataFrame:
    holdings_breakdown_df = pd.DataFrame(records)
    if holdings_breakdown_df.empty:
        return pd.DataFrame()

    for column in NUMERIC_HOLDINGS_COLUMNS:
        if column in holdings_breakdown_df.columns:
            holdings_breakdown_df[column] = pd.to_numeric(holdings_breakdown_df[column], errors="coerce")

    for column in INTEGER_HOLDINGS_COLUMNS:
        if column in holdings_breakdown_df.columns:
            holdings_breakdown_df[column] = pd.to_numeric(holdings_breakdown_df[column], errors="coerce").apply(
                lambda value: int(value) if pd.notna(value) else None
            )

    if "trade_date" in holdings_breakdown_df.columns:
        holdings_breakdown_df["trade_date"] = holdings_breakdown_df["trade_date"].apply(_normalize_trade_date)
        holdings_breakdown_df["age_days"] = holdings_breakdown_df["trade_date"].apply(_holding_age_days)
        holdings_breakdown_df["present_age"] = holdings_breakdown_df["trade_date"].apply(_holding_present_age)
    if "exit_date" in holdings_breakdown_df.columns:
        holdings_breakdown_df["exit_date"] = holdings_breakdown_df["exit_date"].apply(_normalize_trade_date)

    return holdings_breakdown_df


def load_holdings_breakdown_from_supabase() -> pd.DataFrame:
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = f"{supabase_url}/rest/v1/{encoded_table_name}?select=*&order=id.asc"
    headers = _supabase_headers(supabase_key)

    request = Request(endpoint, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings breakdown lookup failed with HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings breakdown lookup failed: {exc.reason}") from exc

    return _prepare_holdings_breakdown_df(records)


def load_active_holdings_breakdown_from_supabase() -> pd.DataFrame:
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = (
        f"{supabase_url}/rest/v1/{encoded_table_name}"
        "?select=*&or=(holding_status.is.null,holding_status.neq.Exited,row_type.eq.SUMMARY)&order=id.asc"
    )
    headers = _supabase_headers(supabase_key)

    request = Request(endpoint, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase active holdings lookup failed with HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase active holdings lookup failed: {exc.reason}") from exc

    return _prepare_holdings_breakdown_df(records)


def load_exited_holdings_breakdown_from_supabase() -> pd.DataFrame:
    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    endpoint = (
        f"{supabase_url}/rest/v1/{encoded_table_name}"
        # Also finds a status typed in other capitals or with a stray line break.
        f"?select=*&holding_status=ilike.*exited*&order=id.asc"
    )
    headers = _supabase_headers(supabase_key)

    request = Request(endpoint, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase exited holdings lookup failed with HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase exited holdings lookup failed: {exc.reason}") from exc

    return _prepare_holdings_breakdown_df(
        [record for record in records if _is_exited_status(record.get("holding_status"))]
    )


def load_holdings_breakdown_for_symbols(symbols: list[str]) -> pd.DataFrame:
    normalized_symbols = sorted({str(symbol).upper().strip() for symbol in symbols if str(symbol).strip()})
    if not normalized_symbols:
        return pd.DataFrame()

    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    symbol_filter = ",".join(quote(symbol, safe="") for symbol in normalized_symbols)
    endpoint = (
        f"{supabase_url}/rest/v1/{encoded_table_name}"
        f"?select=*&symbol=in.({symbol_filter})&order=id.asc"
    )
    headers = _supabase_headers(supabase_key)

    request = Request(endpoint, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings breakdown lookup failed with HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings breakdown lookup failed: {exc.reason}") from exc

    return _prepare_holdings_breakdown_df(records)


def load_holdings_breakdown_for_holdings(holdings_df: pd.DataFrame) -> pd.DataFrame:
    if holdings_df.empty:
        return pd.DataFrame()

    symbols = (
        holdings_df.get("tradingsymbol", pd.Series(dtype=object))
        .dropna()
        .astype(str)
        .str.upper()
        .str.strip()
    )
    isins = (
        holdings_df.get("isin", pd.Series(dtype=object))
        .dropna()
        .astype(str)
        .str.upper()
        .str.strip()
    )
    normalized_symbols = sorted({symbol for symbol in symbols if symbol})
    normalized_isins = sorted({isin for isin in isins if isin})
    if not normalized_symbols and not normalized_isins:
        return pd.DataFrame()

    filters: list[str] = []
    if normalized_symbols:
        symbol_filter = ",".join(quote(symbol, safe="") for symbol in normalized_symbols)
        filters.append(f"symbol.in.({symbol_filter})")
    if normalized_isins:
        isin_filter = ",".join(quote(isin, safe="") for isin in normalized_isins)
        filters.append(f"isin.in.({isin_filter})")

    supabase_url, supabase_key, table_name = _get_supabase_holdings_config()
    encoded_table_name = quote(table_name, safe="")
    filter_query = f"or=({','.join(filters)})"
    endpoint = (
        f"{supabase_url}/rest/v1/{encoded_table_name}"
        f"?select=*&{filter_query}&order=id.asc"
    )
    headers = _supabase_headers(supabase_key)

    request = Request(endpoint, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=60) as response:
            records = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(
            f"Supabase holdings breakdown lookup failed with HTTP {exc.code}: {body or exc.reason}"
        ) from exc
    except URLError as exc:
        raise RuntimeError(f"Supabase holdings breakdown lookup failed: {exc.reason}") from exc

    return _prepare_holdings_breakdown_df(records)


def _normalized_symbol_values(symbols: list[str]) -> list[str]:
    return sorted({str(symbol).upper().strip() for symbol in symbols if str(symbol).strip()})


def _holdings_breakdown_state_df() -> pd.DataFrame:
    state_df = st.session_state.get(HOLDINGS_BREAKDOWN_DF_STATE_KEY)
    if isinstance(state_df, pd.DataFrame):
        return state_df.copy()
    return pd.DataFrame()


def _set_holdings_breakdown_state(df: pd.DataFrame) -> None:
    st.session_state[HOLDINGS_BREAKDOWN_DF_STATE_KEY] = df.copy()


def _load_holdings_breakdown_state() -> pd.DataFrame:
    df = load_holdings_breakdown_from_supabase()
    _set_holdings_breakdown_state(df)
    return df


def _merge_holdings_breakdown_symbols(
    current_df: pd.DataFrame,
    fresh_df: pd.DataFrame,
    symbols: list[str],
) -> pd.DataFrame:
    normalized_symbols = set(_normalized_symbol_values(symbols))
    if not normalized_symbols:
        return current_df

    if current_df.empty or "symbol" not in current_df.columns:
        merged_df = fresh_df.copy()
    else:
        symbol_key = current_df["symbol"].astype(str).str.upper().str.strip()
        merged_df = pd.concat(
            [current_df[~symbol_key.isin(normalized_symbols)], fresh_df],
            ignore_index=True,
        )

    if "id" in merged_df.columns:
        merged_df = merged_df.sort_values("id", kind="stable")
    return merged_df.reset_index(drop=True)


def _refresh_holdings_breakdown_state_for_symbols(symbols: list[str]) -> pd.DataFrame:
    normalized_symbols = _normalized_symbol_values(symbols)
    if not normalized_symbols:
        return _holdings_breakdown_state_df()

    current_df = _holdings_breakdown_state_df()
    if current_df.empty:
        return _load_holdings_breakdown_state()

    fresh_df = load_holdings_breakdown_for_symbols(normalized_symbols)
    merged_df = _merge_holdings_breakdown_symbols(current_df, fresh_df, normalized_symbols)
    _set_holdings_breakdown_state(merged_df)
    return merged_df

def display_holdings_breakdown_df(holdings_breakdown_df: pd.DataFrame, *, show_exited_summary: bool = True) -> None:
    if holdings_breakdown_df.empty:
        st.info("No holdings breakdown found in Supabase.")
        return

    holdings_breakdown_df, unmatched_symbols = enrich_holdings_breakdown_with_ltp(
        holdings_breakdown_df,
        st.session_state.get("ltp_by_symbol", {}),
    )

    #st.subheader("Holdings Breakdown")
    if unmatched_symbols:
        st.warning(
            "No live LTP found for: "
            + ", ".join(unmatched_symbols[:10])
            + ("..." if len(unmatched_symbols) > 10 else "")
        )

    active_breakdown_df = _active_breakdown_df(holdings_breakdown_df)
    if active_breakdown_df.empty:
        if _exited_holdings_summary_df(holdings_breakdown_df).empty:
            st.info("No active holdings found.")
    else:
        display_holdings_breakdown_preview(
            active_breakdown_df,
            enable_crud=True,
            ltp_by_symbol=st.session_state.get("ltp_by_symbol", {}),
        )

    if show_exited_summary:
        display_exited_holdings_summary(holdings_breakdown_df)


def display_supabase_holdings_breakdown(symbols: list[str] | None = None) -> None:
    try:
        holdings_breakdown_df = (
            load_holdings_breakdown_for_symbols(symbols)
            if symbols
            else load_holdings_breakdown_from_supabase()
        )
    except Exception as exc:
        st.warning(f"Could not load holdings breakdown from Supabase: {exc}")
        return

    display_holdings_breakdown_df(holdings_breakdown_df)


def _selected_holding_batches_display_df(
    symbol: str,
    holdings_breakdown_df: pd.DataFrame,
    isin: str | None = None,
) -> pd.DataFrame:
    symbol_key = _normalized_symbol_value(symbol)
    if not symbol_key or holdings_breakdown_df.empty or "symbol" not in holdings_breakdown_df.columns:
        return pd.DataFrame()

    enriched_df, _ = enrich_holdings_breakdown_with_ltp(
        holdings_breakdown_df,
        st.session_state.get("ltp_by_symbol", {}),
    )
    active_df = _active_breakdown_df(enriched_df)
    if active_df.empty or "row_type" not in active_df.columns:
        return pd.DataFrame()

    row_type = active_df["row_type"].astype(str).str.upper().str.strip()
    symbol_series = active_df["symbol"].astype(str).str.upper().str.strip()
    selected_rows = row_type.eq("BATCH") & symbol_series.eq(symbol_key)
    isin_key = str(isin or "").upper().strip()
    if isin_key and "isin" in active_df.columns:
        selected_rows = selected_rows | (
            row_type.eq("BATCH")
            & active_df["isin"].astype(str).str.upper().str.strip().eq(isin_key)
        )
    batch_df = active_df[selected_rows].copy()
    if batch_df.empty:
        return pd.DataFrame()

    if "id" in batch_df.columns:
        batch_df = batch_df.sort_values("id", kind="stable")

    age = (
        batch_df["present_age"]
        if "present_age" in batch_df.columns
        else batch_df.get("age_days", pd.Series(index=batch_df.index, dtype=object))
    )
    return pd.DataFrame(
        {
            "Price": pd.to_numeric(
                batch_df.get("batch_price", pd.Series(index=batch_df.index, dtype=float)),
                errors="coerce",
            ),
            "Qty": pd.to_numeric(
                batch_df.get("batch_qty", pd.Series(index=batch_df.index, dtype=float)),
                errors="coerce",
            ),
            "Age": age,
            "Profit %": pd.to_numeric(
                batch_df.get("batch_pnl_pct", pd.Series(index=batch_df.index, dtype=float)),
                errors="coerce",
            ),
        }
    )


def display_selected_holding_batches(
    symbol: str | None,
    holdings_breakdown_df: pd.DataFrame,
    isin: str | None = None,
) -> None:
    if not symbol:
        st.info("Select a holding row to view batch details.")
        return

    if holdings_breakdown_df.empty:
        st.info("No holdings breakdown data loaded.")
        return

    display_df = _selected_holding_batches_display_df(symbol, holdings_breakdown_df, isin)
    if display_df.empty:
        st.info("No active batch rows found for this symbol or ISIN.")
        return

    st.dataframe(
        display_df,
        width="stretch",
        hide_index=True,
        height=_dataframe_height(len(display_df), max_rows=12),
        column_config={
            "Price": st.column_config.NumberColumn("Price", width="small", format="%.2f"),
            "Qty": st.column_config.NumberColumn("Qty", width="small", format="%d"),
            "Age": st.column_config.TextColumn("Age", width="medium"),
            "Profit %": st.column_config.NumberColumn("Profit %", width="small", format="%.2f%%"),
        },
    )
