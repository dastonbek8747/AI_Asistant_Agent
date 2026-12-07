
from __future__ import annotations

import asyncio
import json
import logging
import operator
import os
import tempfile
import threading
import zipfile

from pathlib import Path
from typing import Any, Optional
from contextlib import contextmanager

import pandas as pd
from langchain_core.tools import tool

logger = logging.getLogger(__name__)

# ============================================================
# CONFIGURATION
# ============================================================

SUPPORTED_INPUT = {
    ".csv", ".xlsx", ".xlsm", ".json", ".parquet",
}

SUPPORTED_OUTPUT = {
    ".csv", ".xlsx", ".json", ".parquet",
}

DEFAULT_OUTPUT_DIR = Path("../static/creating_files/data")
DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MAX_PREVIEW_ROWS = 100

FILTER_OPERATORS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
}

# ============================================================
# FILE SAFETY
# ============================================================

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _get_file_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())

    with _LOCKS_GUARD:
        if key not in _LOCKS:
            _LOCKS[key] = threading.RLock()
        return _LOCKS[key]


@contextmanager
def _file_lock(path: Path):
    lock = _get_file_lock(path)
    with lock:
        yield


def _path(value: str) -> Path:
    if not value or not str(value).strip():
        raise ValueError("File path cannot be empty.")
    return Path(value).expanduser().resolve()


def _check_input(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    if not path.is_file():
        raise ValueError(f"Not a file: {path}")
    if path.suffix.lower() not in SUPPORTED_INPUT:
        raise ValueError(
            f"Unsupported input format: {path.suffix}. "
            f"Supported: {sorted(SUPPORTED_INPUT)}"
        )
    if path.stat().st_size == 0:
        raise ValueError(f"File is empty: {path}")


def _validate_excel_file(path: Path) -> None:
    """Check Excel ZIP archive structure and its members."""

    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return

    if not zipfile.is_zipfile(path):
        raise zipfile.BadZipFile(
            f"Invalid Excel archive: {path}. "
            "The file is not a valid XLSX/XLSM ZIP file."
        )

    try:
        with zipfile.ZipFile(path, "r") as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise zipfile.BadZipFile(
                    f"Corrupted archive member: {bad_member}"
                )
    except zipfile.BadZipFile as exc:
        raise zipfile.BadZipFile(
            f"Excel file is corrupted or incomplete: {path}. {exc}"
        ) from exc


def _validate_json_list(value: str, name: str) -> list:
    try:
        result = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{name} must contain valid JSON: {exc}") from exc

    if not isinstance(result, list):
        raise ValueError(f"{name} must be a JSON list.")
    return result


def _validate_json_dict(value: str, name: str) -> dict:
    try:
        result = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{name} must contain valid JSON: {exc}") from exc

    if not isinstance(result, dict):
        raise ValueError(f"{name} must be a JSON object.")
    return result


def _check_columns(df: pd.DataFrame, columns: list) -> None:
    if not isinstance(columns, list):
        raise ValueError("Columns must be a list.")

    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise ValueError(
            f"Columns not found: {missing}. "
            f"Available columns: {list(df.columns)}"
        )


def _read_df(
    file_path: str,
    sheet_name: Any = 0,
    encoding: str = "utf-8",
    delimiter: Optional[str] = None,
    nrows: Optional[int] = None,
) -> pd.DataFrame:
    path = _path(file_path)

    # Lock stays active until Pandas finishes reading the file.
    with _file_lock(path):
        _check_input(path)
        extension = path.suffix.lower()

        if extension == ".csv":
            kwargs = {
                "filepath_or_buffer": path,
                "encoding": encoding,
                "nrows": nrows,
            }
            if delimiter:
                kwargs["sep"] = delimiter
            return pd.read_csv(**kwargs)

        if extension in {".xlsx", ".xlsm"}:
            _validate_excel_file(path)
            return pd.read_excel(
                path,
                sheet_name=sheet_name,
                nrows=nrows,
                engine="openpyxl",
            )

        if extension == ".json":
            return pd.read_json(path)

        if extension == ".parquet":
            return pd.read_parquet(path)

    raise ValueError(f"Unsupported format: {path.suffix}")


def _validate_saved_excel(path: Path) -> None:
    if path.suffix.lower() != ".xlsx":
        return

    if not zipfile.is_zipfile(path):
        raise zipfile.BadZipFile(
            f"Generated Excel file is not a valid ZIP archive: {path}"
        )

    with zipfile.ZipFile(path, "r") as archive:
        bad_member = archive.testzip()
        if bad_member is not None:
            raise zipfile.BadZipFile(
                f"Generated Excel file has a corrupted member: {bad_member}"
            )


def _save_df(
    df: pd.DataFrame,
    output_path: str,
    sheet_name: str = "Data",
    index: bool = False,
) -> str:
    path = _path(output_path)

    if path.suffix.lower() not in SUPPORTED_OUTPUT:
        raise ValueError(
            f"Unsupported output format: {path.suffix}. "
            f"Supported: {sorted(SUPPORTED_OUTPUT)}"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    extension = path.suffix.lower()
    temp_path = None

    # Save to a temporary file first. Replace target only after success.
    with _file_lock(path):
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{path.stem}_",
                suffix=path.suffix,
                dir=str(path.parent),
            )
            os.close(fd)
            temp_path = Path(temp_name)

            if extension == ".csv":
                df.to_csv(
                    temp_path,
                    index=index,
                    encoding="utf-8-sig",
                )

            elif extension == ".xlsx":
                df.to_excel(
                    temp_path,
                    index=index,
                    sheet_name=(sheet_name or "Data")[:31],
                    engine="openpyxl",
                )

            elif extension == ".json":
                df.to_json(
                    temp_path,
                    orient="records",
                    force_ascii=False,
                    indent=2,
                    date_format="iso",
                )

            elif extension == ".parquet":
                df.to_parquet(temp_path, index=index)

            if not temp_path.exists() or temp_path.stat().st_size == 0:
                raise IOError("Output file was not generated correctly.")

            if extension == ".xlsx":
                _validate_saved_excel(temp_path)

            os.replace(temp_path, path)
            return str(path)

        except Exception:
            logger.exception("Failed to save file: %s", path)
            raise

        finally:
            if temp_path is not None and temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    logger.warning("Could not remove temporary file: %s", temp_path)


def _json_result(data: Any) -> str:
    return json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        default=str,
    )


def _preview(df: pd.DataFrame, rows: int = 10) -> dict:
    rows = max(0, min(int(rows), MAX_PREVIEW_ROWS))
    preview_df = df.head(rows)

    records = json.loads(
        preview_df.to_json(
            orient="records",
            date_format="iso",
            force_ascii=False,
        )
    )

    return {
        "rows": len(df),
        "columns": len(df.columns),
        "column_names": [str(c) for c in df.columns],
        "preview_count": len(records),
        "preview": records,
    }


def _validate_limit(value: int, name: str = "limit") -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} cannot be negative.")


def _filter_dataframe(
    df: pd.DataFrame,
    conditions: list[dict],
    logic: str = "and",
) -> pd.DataFrame:
    if not isinstance(conditions, list):
        raise ValueError("conditions must be a JSON list.")

    if not conditions:
        return df.copy()

    logic = str(logic).lower()
    if logic not in {"and", "or"}:
        raise ValueError("logic must be 'and' or 'or'.")

    masks = []

    for condition in conditions:
        if not isinstance(condition, dict):
            raise ValueError("Each condition must be a JSON object.")

        column = condition.get("column")
        op = condition.get("operator")
        value = condition.get("value")

        if column not in df.columns:
            raise ValueError(f"Column not found: {column}")

        if op == "contains":
            mask = df[column].astype("string").str.contains(
                str(value), case=False, na=False, regex=False
            )

        elif op == "startswith":
            mask = df[column].astype("string").str.startswith(
                str(value), na=False
            )

        elif op == "endswith":
            mask = df[column].astype("string").str.endswith(
                str(value), na=False
            )

        elif op == "in":
            if not isinstance(value, list):
                raise ValueError("'in' value must be a JSON list.")
            mask = df[column].isin(value)

        elif op == "not_in":
            if not isinstance(value, list):
                raise ValueError("'not_in' value must be a JSON list.")
            mask = ~df[column].isin(value)

        elif op == "is_null":
            mask = df[column].isna()

        elif op == "not_null":
            mask = df[column].notna()

        elif op in FILTER_OPERATORS:
            try:
                mask = FILTER_OPERATORS[op](df[column], value)
            except (TypeError, ValueError):
                numeric_column = pd.to_numeric(
                    df[column], errors="coerce"
                )
                numeric_value = pd.to_numeric(
                    pd.Series([value]), errors="raise"
                ).iloc[0]
                mask = FILTER_OPERATORS[op](
                    numeric_column, numeric_value
                )

        else:
            raise ValueError(f"Unsupported filter operator: {op}")

        masks.append(mask.fillna(False))

    result_mask = masks[0]
    for mask in masks[1:]:
        result_mask = (
            result_mask & mask if logic == "and"
            else result_mask | mask
        )

    return df.loc[result_mask].copy()


# ============================================================
# 1. FILE INFORMATION AND READING
# ============================================================

@tool
async def pandas_file_info(file_path: str) -> str:
    """Get file size, format, row count, column count and schema."""

    def run():
        path = _path(file_path)
        df = _read_df(str(path))
        size = path.stat().st_size

        return {
            "file_path": str(path),
            "file_name": path.name,
            "format": path.suffix.lower(),
            "size_bytes": size,
            "size_mb": round(size / (1024 * 1024), 3),
            "rows": len(df),
            "columns": len(df.columns),
            "schema": {
                str(c): str(dtype)
                for c, dtype in df.dtypes.items()
            },
            "missing_values": {
                str(c): int(count)
                for c, count in df.isna().sum().items()
            },
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        logger.exception("pandas_file_info failed")
        return f"File info error: {type(exc).__name__}: {exc}"


@tool
async def pandas_read_file(
    file_path: str,
    sheet_name: str = "",
    limit: int = 20,
    encoding: str = "utf-8",
) -> str:
    """Read CSV, Excel, JSON or Parquet and return a preview."""

    def run():
        _validate_limit(limit)
        selected_sheet = sheet_name if sheet_name else 0

        df = _read_df(
            file_path,
            sheet_name=selected_sheet,
            encoding=encoding,
        )
        result = _preview(df, limit)
        result["file_path"] = str(_path(file_path))
        return result

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        logger.exception("pandas_read_file failed")
        return f"Read file error: {type(exc).__name__}: {exc}"


@tool
async def pandas_read_excel_sheets(file_path: str) -> str:
    """List all sheet names and dimensions in an Excel workbook."""

    def run():
        path = _path(file_path)

        with _file_lock(path):
            _check_input(path)
            if path.suffix.lower() not in {".xlsx", ".xlsm"}:
                raise ValueError("File must be .xlsx or .xlsm")

            _validate_excel_file(path)
            results = []

            with pd.ExcelFile(path, engine="openpyxl") as excel:
                for sheet in excel.sheet_names:
                    df = excel.parse(sheet_name=sheet, nrows=5)
                    results.append({
                        "sheet_name": sheet,
                        "preview_rows": len(df),
                        "columns": [str(c) for c in df.columns],
                    })

            return {"file": str(path), "sheets": results}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        logger.exception("pandas_read_excel_sheets failed")
        return f"Excel sheets error: {type(exc).__name__}: {exc}"


@tool
async def pandas_get_head(file_path: str, rows: int = 10) -> str:
    """Return the first N rows of a dataset."""

    def run():
        _validate_limit(rows, "rows")
        df = _read_df(file_path)
        return _preview(df.head(rows), rows)

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Head error: {type(exc).__name__}: {exc}"


@tool
async def pandas_get_tail(file_path: str, rows: int = 10) -> str:
    """Return the last N rows of a dataset."""

    def run():
        _validate_limit(rows, "rows")
        df = _read_df(file_path)
        return _preview(df.tail(rows), rows)

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Tail error: {type(exc).__name__}: {exc}"


# ============================================================
# 2. CREATE AND EXPORT DATA
# ============================================================

@tool
async def pandas_create_dataframe(data_json: str, output_path: str) -> str:
    """Create a dataset from JSON records and save it."""

    def run():
        data = _validate_json_list(data_json, "data_json")
        if any(not isinstance(row, dict) for row in data):
            raise ValueError("Every record must be a JSON object.")

        df = pd.DataFrame(data)
        saved = _save_df(df, output_path)
        return {"saved_path": saved, **_preview(df, 10)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Create DataFrame error: {type(exc).__name__}: {exc}"


@tool
async def pandas_export_file(
    file_path: str,
    output_path: str,
    sheet_name: str = "Data",
    include_index: bool = False,
) -> str:
    """Convert a dataset to CSV, XLSX, JSON or Parquet."""

    def run():
        df = _read_df(file_path)
        saved = _save_df(
            df, output_path,
            sheet_name=sheet_name,
            index=include_index,
        )
        return {
            "output_path": saved,
            "rows": len(df),
            "columns": len(df.columns),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Export error: {type(exc).__name__}: {exc}"


# ============================================================
# 3. COLUMN OPERATIONS
# ============================================================

@tool
async def pandas_select_columns(
    file_path: str,
    columns_json: str,
    output_path: str,
) -> str:
    """Keep only selected columns."""

    def run():
        columns = _validate_json_list(columns_json, "columns_json")
        df = _read_df(file_path)
        _check_columns(df, columns)
        result = df[columns].copy()
        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Select columns error: {type(exc).__name__}: {exc}"


@tool
async def pandas_drop_columns(
    file_path: str,
    columns_json: str,
    output_path: str,
) -> str:
    """Remove selected columns."""

    def run():
        columns = _validate_json_list(columns_json, "columns_json")
        df = _read_df(file_path)
        _check_columns(df, columns)
        result = df.drop(columns=columns)
        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Drop columns error: {type(exc).__name__}: {exc}"


@tool
async def pandas_rename_columns(
    file_path: str,
    rename_mapping_json: str,
    output_path: str,
) -> str:
    """Rename columns using a JSON object mapping."""

    def run():
        mapping = _validate_json_dict(
            rename_mapping_json, "rename_mapping_json"
        )
        df = _read_df(file_path)
        _check_columns(df, list(mapping.keys()))
        result = df.rename(columns=mapping)
        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "columns": [str(c) for c in result.columns],
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Rename columns error: {type(exc).__name__}: {exc}"


@tool
async def pandas_add_column(
    file_path: str,
    column_name: str,
    values_json: str,
    output_path: str,
) -> str:
    """Add a new column from a JSON list matching the row count."""

    def run():
        values = _validate_json_list(values_json, "values_json")
        df = _read_df(file_path)

        if len(values) != len(df):
            raise ValueError(
                f"Expected {len(df)} values, got {len(values)}"
            )

        result = df.copy()
        result[column_name] = values
        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Add column error: {type(exc).__name__}: {exc}"


@tool
async def pandas_drop_rows(
    file_path: str,
    row_indexes_json: str,
    output_path: str,
) -> str:
    """Remove rows by zero-based DataFrame index labels."""

    def run():
        indexes = _validate_json_list(
            row_indexes_json, "row_indexes_json"
        )
        df = _read_df(file_path)
        result = df.drop(index=indexes)
        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "removed_rows": len(df) - len(result),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Drop rows error: {type(exc).__name__}: {exc}"


# ============================================================
# 4. FILTER AND SORT
# ============================================================

@tool
async def pandas_filter_rows(
    file_path: str,
    conditions_json: str,
    output_path: str,
    logic: str = "and",
) -> str:
    """Filter rows using predefined safe operators."""

    def run():
        conditions = _validate_json_list(
            conditions_json, "conditions_json"
        )
        df = _read_df(file_path)
        result = _filter_dataframe(df, conditions, logic)
        saved = _save_df(result, output_path)

        return {
            "saved_path": saved,
            "original_rows": len(df),
            "filtered_rows": len(result),
            "removed_rows": len(df) - len(result),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Filter error: {type(exc).__name__}: {exc}"


@tool
async def pandas_sort_values(
    file_path: str,
    sort_columns_json: str,
    output_path: str,
    ascending: bool = True,
) -> str:
    """Sort rows by one or more columns."""

    def run():
        columns = _validate_json_list(
            sort_columns_json, "sort_columns_json"
        )
        if not columns:
            raise ValueError("Provide at least one sort column.")

        df = _read_df(file_path)
        _check_columns(df, columns)
        result = df.sort_values(
            by=columns,
            ascending=ascending,
            na_position="last",
        )
        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Sort error: {type(exc).__name__}: {exc}"


@tool
async def pandas_sample_rows(
    file_path: str,
    count: int = 10,
    output_path: str = "",
    random_state: int = 42,
) -> str:
    """Get a random sample of rows. Optionally save the result."""

    def run():
        _validate_limit(count, "count")
        df = _read_df(file_path)
        result = df.sample(
            n=min(count, len(df)),
            random_state=random_state,
        )
        saved = _save_df(result, output_path) if output_path else None
        return {"saved_path": saved, **_preview(result, count)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Sample error: {type(exc).__name__}: {exc}"


# ============================================================
# 5. MISSING VALUES AND DUPLICATES
# ============================================================

@tool
async def pandas_missing_values_report(file_path: str) -> str:
    """Report missing values and percentages per column."""

    def run():
        df = _read_df(file_path)
        missing = df.isna().sum()
        percentages = (df.isna().mean() * 100).round(2)

        return {
            "total_rows": len(df),
            "total_missing_values": int(missing.sum()),
            "columns": {
                str(column): {
                    "missing_count": int(missing[column]),
                    "missing_percent": float(percentages[column]),
                }
                for column in df.columns
            },
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Missing values report error: {type(exc).__name__}: {exc}"


@tool
async def pandas_fill_missing_values(
    file_path: str,
    strategy: str,
    output_path: str,
    columns_json: str = "",
    fill_value: str = "",
) -> str:
    """Fill missing values using constant, zero, mean, median, mode, forward or backward."""

    def run():
        df = _read_df(file_path)
        result = df.copy()

        columns = (
            _validate_json_list(columns_json, "columns_json")
            if columns_json else list(result.columns)
        )
        _check_columns(result, columns)

        allowed = {
            "constant", "zero", "mean", "median",
            "mode", "forward", "backward",
        }
        if strategy not in allowed:
            raise ValueError(f"Unsupported strategy: {sorted(allowed)}")

        for column in columns:
            series = result[column]

            if strategy == "constant":
                result[column] = series.fillna(fill_value)
            elif strategy == "zero":
                result[column] = series.fillna(0)
            elif strategy == "mean":
                if not pd.api.types.is_numeric_dtype(series):
                    raise ValueError(f"Mean requires numeric column: {column}")
                result[column] = series.fillna(series.mean())
            elif strategy == "median":
                if not pd.api.types.is_numeric_dtype(series):
                    raise ValueError(f"Median requires numeric column: {column}")
                result[column] = series.fillna(series.median())
            elif strategy == "mode":
                modes = series.mode(dropna=True)
                if not modes.empty:
                    result[column] = series.fillna(modes.iloc[0])
            elif strategy == "forward":
                result[column] = series.ffill()
            elif strategy == "backward":
                result[column] = series.bfill()

        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "missing_before": int(df.isna().sum().sum()),
            "missing_after": int(result.isna().sum().sum()),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Fill missing values error: {type(exc).__name__}: {exc}"


@tool
async def pandas_drop_missing_rows(
    file_path: str,
    output_path: str,
    how: str = "any",
    subset_json: str = "",
) -> str:
    """Drop rows containing missing values."""

    def run():
        if how not in {"any", "all"}:
            raise ValueError("how must be 'any' or 'all'.")

        df = _read_df(file_path)
        subset = (
            _validate_json_list(subset_json, "subset_json")
            if subset_json else None
        )
        if subset is not None:
            _check_columns(df, subset)

        result = df.dropna(how=how, subset=subset)
        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "removed_rows": len(df) - len(result),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Drop missing rows error: {type(exc).__name__}: {exc}"


@tool
async def pandas_remove_duplicates(
    file_path: str,
    output_path: str,
    subset_json: str = "",
    keep: str = "first",
) -> str:
    """Remove duplicate rows. keep: first, last or false."""

    def run():
        df = _read_df(file_path)
        subset = (
            _validate_json_list(subset_json, "subset_json")
            if subset_json else None
        )
        if subset is not None:
            _check_columns(df, subset)

        if keep not in {"first", "last", "false"}:
            raise ValueError("keep must be first, last or false.")

        keep_value = False if keep == "false" else keep
        result = df.drop_duplicates(subset=subset, keep=keep_value)
        saved = _save_df(result, output_path)

        return {
            "saved_path": saved,
            "duplicates_removed": len(df) - len(result),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Remove duplicates error: {type(exc).__name__}: {exc}"


# ============================================================
# 6. DATA TYPE AND TEXT CLEANING
# ============================================================

@tool
async def pandas_convert_types(
    file_path: str,
    type_mapping_json: str,
    output_path: str,
) -> str:
    """Convert column types: int, float, string, bool, datetime, category."""

    def run():
        mapping = _validate_json_dict(
            type_mapping_json, "type_mapping_json"
        )
        df = _read_df(file_path)
        _check_columns(df, list(mapping.keys()))
        result = df.copy()

        for column, dtype in mapping.items():
            if dtype == "int":
                result[column] = pd.to_numeric(
                    result[column], errors="raise"
                ).astype("Int64")
            elif dtype == "float":
                result[column] = pd.to_numeric(
                    result[column], errors="raise"
                )
            elif dtype == "string":
                result[column] = result[column].astype("string")
            elif dtype == "bool":
                result[column] = result[column].astype("boolean")
            elif dtype == "datetime":
                result[column] = pd.to_datetime(
                    result[column], errors="raise"
                )
            elif dtype == "category":
                result[column] = result[column].astype("category")
            else:
                raise ValueError(f"Unsupported dtype: {dtype}")

        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "schema": {str(c): str(t) for c, t in result.dtypes.items()},
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Convert types error: {type(exc).__name__}: {exc}"


@tool
async def pandas_clean_text(
    file_path: str,
    columns_json: str,
    output_path: str,
    operation: str = "strip",
    lowercase: bool = False,
) -> str:
    """Clean text columns: strip, remove_spaces, remove_special_chars, replace_multiple_spaces."""

    def run():
        columns = _validate_json_list(columns_json, "columns_json")
        df = _read_df(file_path)
        _check_columns(df, columns)
        result = df.copy()

        allowed = {
            "strip", "remove_spaces",
            "remove_special_chars", "replace_multiple_spaces",
        }
        if operation not in allowed:
            raise ValueError(f"Unsupported operation: {sorted(allowed)}")

        for column in columns:
            series = result[column].astype("string")

            if operation == "strip":
                series = series.str.strip()
            elif operation == "remove_spaces":
                series = series.str.replace(" ", "", regex=False)
            elif operation == "remove_special_chars":
                series = series.str.replace(
                    r"[^A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ0-9\s]",
                    "",
                    regex=True,
                )
            elif operation == "replace_multiple_spaces":
                series = series.str.replace(
                    r"\s+", " ", regex=True
                ).str.strip()

            if lowercase:
                series = series.str.lower()

            result[column] = series

        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Clean text error: {type(exc).__name__}: {exc}"


@tool
async def pandas_extract_datetime_parts(
    file_path: str,
    source_column: str,
    output_prefix: str,
    output_path: str,
) -> str:
    """Extract year, month, day and weekday from a date column."""

    def run():
        df = _read_df(file_path)
        _check_columns(df, [source_column])
        result = df.copy()

        dates = pd.to_datetime(result[source_column], errors="coerce")
        result[f"{output_prefix}_year"] = dates.dt.year
        result[f"{output_prefix}_month"] = dates.dt.month
        result[f"{output_prefix}_day"] = dates.dt.day
        result[f"{output_prefix}_weekday"] = dates.dt.day_name()

        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Datetime extraction error: {type(exc).__name__}: {exc}"


# ============================================================
# 7. NUMERIC OPERATIONS
# ============================================================

@tool
async def pandas_calculate_column(
    file_path: str,
    output_column: str,
    left_column: str,
    operation: str,
    right_value: str,
    output_path: str,
    right_is_column: bool = False,
) -> str:
    """Create a calculated numeric column."""

    def run():
        df = _read_df(file_path)
        _check_columns(df, [left_column])

        left = pd.to_numeric(df[left_column], errors="raise")

        if right_is_column:
            _check_columns(df, [right_value])
            right = pd.to_numeric(df[right_value], errors="raise")
        else:
            right = float(right_value)

        operations = {
            "add": operator.add,
            "subtract": operator.sub,
            "multiply": operator.mul,
            "divide": operator.truediv,
            "modulo": operator.mod,
            "power": operator.pow,
        }

        if operation not in operations:
            raise ValueError(f"Unsupported operation: {operation}")

        if operation in {"divide", "modulo"}:
            if isinstance(right, pd.Series):
                if (right == 0).any():
                    raise ValueError("Division/modulo by zero detected.")
            elif right == 0:
                raise ValueError("Division/modulo by zero.")

        result = df.copy()
        result[output_column] = operations[operation](left, right)
        saved = _save_df(result, output_path)

        return {
            "saved_path": saved,
            "created_column": output_column,
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Calculate column error: {type(exc).__name__}: {exc}"


@tool
async def pandas_normalize_column(
    file_path: str,
    column: str,
    output_column: str,
    output_path: str,
    method: str = "minmax",
) -> str:
    """Normalize a numeric column using minmax or zscore."""

    def run():
        df = _read_df(file_path)
        _check_columns(df, [column])
        values = pd.to_numeric(df[column], errors="raise")
        result = df.copy()

        if method == "minmax":
            minimum = values.min()
            maximum = values.max()
            normalized = (
                values * 0 if maximum == minimum
                else (values - minimum) / (maximum - minimum)
            )

        elif method == "zscore":
            std = values.std()
            normalized = (
                values * 0
                if pd.isna(std) or std == 0
                else (values - values.mean()) / std
            )

        else:
            raise ValueError("method must be minmax or zscore.")

        result[output_column] = normalized
        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "method": method,
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Normalize error: {type(exc).__name__}: {exc}"


# ============================================================
# 8. STATISTICS AND ANALYSIS
# ============================================================

@tool
async def pandas_describe(
    file_path: str,
    include_all: bool = True,
) -> str:
    """Generate descriptive statistics for the dataset."""

    def run():
        df = _read_df(file_path)
        description = df.describe(
            include="all" if include_all else None
        )

        return {
            "shape": list(df.shape),
            "statistics": json.loads(
                description.to_json(
                    orient="index",
                    date_format="iso",
                )
            ),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Describe error: {type(exc).__name__}: {exc}"


@tool
async def pandas_numeric_summary(file_path: str) -> str:
    """Calculate numeric column statistics."""

    def run():
        df = _read_df(file_path)
        numeric = df.select_dtypes(include="number")

        if numeric.empty:
            return {"message": "No numeric columns found"}

        summary = {}
        for column in numeric.columns:
            series = numeric[column]
            summary[str(column)] = {
                "count": int(series.count()),
                "mean": series.mean(),
                "median": series.median(),
                "std": series.std(),
                "min": series.min(),
                "max": series.max(),
                "sum": series.sum(),
                "variance": series.var(),
                "missing": int(series.isna().sum()),
            }
        return summary

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Numeric summary error: {type(exc).__name__}: {exc}"


@tool
async def pandas_value_counts(
    file_path: str,
    column: str,
    limit: int = 50,
    include_null: bool = True,
) -> str:
    """Count unique values in a column."""

    def run():
        _validate_limit(limit)
        df = _read_df(file_path)
        _check_columns(df, [column])

        counts = df[column].value_counts(
            dropna=not include_null
        ).head(limit)

        return {
            "column": column,
            "unique_values": int(df[column].nunique(dropna=False)),
            "counts": [
                {"value": str(value), "count": int(count)}
                for value, count in counts.items()
            ],
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Value counts error: {type(exc).__name__}: {exc}"


@tool
async def pandas_correlation(
    file_path: str,
    method: str = "pearson",
) -> str:
    """Calculate correlation: pearson, kendall or spearman."""

    def run():
        if method not in {"pearson", "kendall", "spearman"}:
            raise ValueError("method must be pearson, kendall or spearman.")

        df = _read_df(file_path)
        numeric = df.select_dtypes(include="number")

        if numeric.shape[1] < 2:
            raise ValueError("At least two numeric columns are required.")

        result = numeric.corr(method=method)
        return {
            "method": method,
            "correlation": json.loads(result.to_json(orient="index")),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Correlation error: {type(exc).__name__}: {exc}"


@tool
async def pandas_groupby_aggregate(
    file_path: str,
    group_columns_json: str,
    aggregations_json: str,
    output_path: str,
) -> str:
    """Group data and calculate aggregations."""

    def run():
        groups = _validate_json_list(
            group_columns_json, "group_columns_json"
        )
        aggregations = _validate_json_dict(
            aggregations_json, "aggregations_json"
        )

        if not groups:
            raise ValueError("At least one group column is required.")
        if not aggregations:
            raise ValueError("At least one aggregation is required.")

        df = _read_df(file_path)
        _check_columns(df, groups + list(aggregations.keys()))

        allowed = {
            "sum", "mean", "median", "min", "max",
            "count", "nunique", "std", "var", "first", "last",
        }

        for column, functions in aggregations.items():
            if not isinstance(functions, list) or not functions:
                raise ValueError(
                    f"Aggregations for {column} must be a non-empty list."
                )
            for function in functions:
                if function not in allowed:
                    raise ValueError(f"Unsupported aggregation: {function}")

        result = (
            df.groupby(groups, dropna=False)
            .agg(aggregations)
            .reset_index()
        )

        result.columns = [
            "_".join(str(part) for part in column if str(part))
            if isinstance(column, tuple) else str(column)
            for column in result.columns
        ]

        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Groupby error: {type(exc).__name__}: {exc}"


# ============================================================
# 9. PIVOT AND CROSSTAB
# ============================================================

@tool
async def pandas_pivot_table(
    file_path: str,
    index_columns_json: str,
    values_columns_json: str,
    output_path: str,
    columns_json: str = "",
    aggfunc: str = "mean",
) -> str:
    """Create a pivot table."""

    def run():
        index_columns = _validate_json_list(
            index_columns_json, "index_columns_json"
        )
        values_columns = _validate_json_list(
            values_columns_json, "values_columns_json"
        )
        pivot_columns = (
            _validate_json_list(columns_json, "columns_json")
            if columns_json else None
        )

        if not index_columns or not values_columns:
            raise ValueError("Index and values columns cannot be empty.")

        df = _read_df(file_path)
        all_columns = index_columns + values_columns + (pivot_columns or [])
        _check_columns(df, all_columns)

        allowed = {"sum", "mean", "median", "count", "min", "max"}
        if aggfunc not in allowed:
            raise ValueError(f"Unsupported aggfunc: {aggfunc}")

        result = pd.pivot_table(
            df,
            index=index_columns,
            columns=pivot_columns,
            values=values_columns,
            aggfunc=aggfunc,
        ).reset_index()

        result.columns = [
            "_".join(map(str, c)).strip("_")
            if isinstance(c, tuple) else str(c)
            for c in result.columns
        ]

        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Pivot table error: {type(exc).__name__}: {exc}"


@tool
async def pandas_crosstab(
    file_path: str,
    row_column: str,
    column_column: str,
    output_path: str,
) -> str:
    """Create a frequency cross-tabulation."""

    def run():
        df = _read_df(file_path)
        _check_columns(df, [row_column, column_column])

        result = pd.crosstab(
            df[row_column],
            df[column_column],
            margins=True,
        ).reset_index()

        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Crosstab error: {type(exc).__name__}: {exc}"


# ============================================================
# 10. MERGE AND CONCAT
# ============================================================

@tool
async def pandas_merge_files(
    left_file: str,
    right_file: str,
    output_path: str,
    left_on: str,
    right_on: str = "",
    how: str = "inner",
) -> str:
    """Merge two datasets using a key column."""

    def run():
        if how not in {"inner", "left", "right", "outer"}:
            raise ValueError("how must be inner, left, right or outer.")

        left = _read_df(left_file)
        right = _read_df(right_file)
        right_key = right_on if right_on else left_on

        _check_columns(left, [left_on])
        _check_columns(right, [right_key])

        result = pd.merge(
            left,
            right,
            left_on=left_on,
            right_on=right_key,
            how=how,
            suffixes=("_left", "_right"),
        )

        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "merge_type": how,
            "rows": len(result),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Merge error: {type(exc).__name__}: {exc}"


@tool
async def pandas_concat_files(
    file_paths_json: str,
    output_path: str,
    axis: int = 0,
    join: str = "outer",
) -> str:
    """Concatenate multiple datasets along rows or columns."""

    def run():
        paths = _validate_json_list(file_paths_json, "file_paths_json")

        if len(paths) < 2:
            raise ValueError("At least two input files are required.")
        if axis not in {0, 1}:
            raise ValueError("axis must be 0 or 1.")
        if join not in {"outer", "inner"}:
            raise ValueError("join must be outer or inner.")

        frames = [_read_df(path) for path in paths]
        result = pd.concat(
            frames,
            axis=axis,
            join=join,
            ignore_index=(axis == 0),
        )

        saved = _save_df(result, output_path)
        return {
            "saved_path": saved,
            "input_files": len(paths),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Concat error: {type(exc).__name__}: {exc}"


# ============================================================
# 11. ROWS AND INDEX
# ============================================================

@tool
async def pandas_reset_index(
    file_path: str,
    output_path: str,
    drop_old_index: bool = True,
) -> str:
    """Reset the DataFrame index."""

    def run():
        df = _read_df(file_path)
        result = df.reset_index(drop=drop_old_index)
        saved = _save_df(result, output_path)
        return {"saved_path": saved, **_preview(result)}

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Reset index error: {type(exc).__name__}: {exc}"


@tool
async def pandas_append_rows(
    file_path: str,
    rows_json: str,
    output_path: str,
) -> str:
    """Append JSON records to an existing dataset."""

    def run():
        rows = _validate_json_list(rows_json, "rows_json")
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("Every appended row must be a JSON object.")

        df = _read_df(file_path)
        new_df = pd.DataFrame(rows)
        result = pd.concat([df, new_df], ignore_index=True)
        saved = _save_df(result, output_path)

        return {
            "saved_path": saved,
            "added_rows": len(new_df),
            **_preview(result),
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Append rows error: {type(exc).__name__}: {exc}"


# ============================================================
# 12. DATASET VALIDATION
# ============================================================

@tool
async def pandas_validate_dataset(
    file_path: str,
    required_columns_json: str = "",
    unique_columns_json: str = "",
) -> str:
    """Validate required columns, duplicates, missing values and types."""

    def run():
        df = _read_df(file_path)

        required = (
            _validate_json_list(
                required_columns_json, "required_columns_json"
            )
            if required_columns_json else []
        )
        unique_columns = (
            _validate_json_list(
                unique_columns_json, "unique_columns_json"
            )
            if unique_columns_json else []
        )

        missing_required = [
            column for column in required
            if column not in df.columns
        ]

        unique_errors = {}
        for column in unique_columns:
            if column not in df.columns:
                unique_errors[column] = "Column not found"
                continue

            duplicate_count = int(df[column].duplicated().sum())
            if duplicate_count:
                unique_errors[column] = {
                    "duplicate_values": duplicate_count
                }

        return {
            "valid": not missing_required and not unique_errors,
            "rows": len(df),
            "columns": len(df.columns),
            "missing_required_columns": missing_required,
            "unique_column_errors": unique_errors,
            "missing_values": {
                str(column): int(count)
                for column, count in df.isna().sum().items()
            },
            "duplicate_rows": int(df.duplicated().sum()),
            "schema": {
                str(column): str(dtype)
                for column, dtype in df.dtypes.items()
            },
        }

    try:
        return _json_result(await asyncio.to_thread(run))
    except Exception as exc:
        return f"Dataset validation error: {type(exc).__name__}: {exc}"


# ============================================================
# 13. REGISTRY
# ============================================================

PANDAS_TOOLS = [
    # File reading and information
    pandas_file_info,
    pandas_read_file,
    pandas_read_excel_sheets,
    pandas_get_head,
    pandas_get_tail,

    # Creation and export
    pandas_create_dataframe,
    pandas_export_file,

    # Column and row operations
    pandas_select_columns,
    pandas_drop_columns,
    pandas_rename_columns,
    pandas_add_column,
    pandas_drop_rows,

    # Filter and sort
    pandas_filter_rows,
    pandas_sort_values,
    pandas_sample_rows,

    # Missing values and duplicates
    pandas_missing_values_report,
    pandas_fill_missing_values,
    pandas_drop_missing_rows,
    pandas_remove_duplicates,

    # Type and text cleaning
    pandas_convert_types,
    pandas_clean_text,
    pandas_extract_datetime_parts,

    # Numeric operations
    pandas_calculate_column,
    pandas_normalize_column,

    # Analysis
    pandas_describe,
    pandas_numeric_summary,
    pandas_value_counts,
    pandas_correlation,
    pandas_groupby_aggregate,

    # Pivot and cross-tab
    pandas_pivot_table,
    pandas_crosstab,

    # Merge and concat
    pandas_merge_files,
    pandas_concat_files,

    # Index and rows
    pandas_reset_index,
    pandas_append_rows,

    # Validation
    pandas_validate_dataset,
]
