from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile

from copy import copy
from pathlib import Path
from typing import Any, Callable, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.comments import Comment
from openpyxl.formatting.rule import (
    CellIsRule,
    ColorScaleRule,
    FormulaRule,
)
from openpyxl.styles import (
    Alignment,
    Border,
    Font,
    PatternFill,
    Side,
)
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.dimensions import ColumnDimension
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import (
    get_column_letter,
    range_boundaries,
)
from openpyxl.workbook.defined_name import DefinedName

from langchain_core.tools import tool

logger = logging.getLogger(__name__)

# ============================================================
# CONFIGURATION
# ============================================================

SUPPORTED_EXTENSIONS = {".xlsx", ".xlsm"}

LOAD_RETRIES = 3
LOAD_RETRY_DELAY = 0.2

# Ushbu lock faqat shu Python process ichidagi operatsiyalarni himoya qiladi.
_EXCEL_OPERATION_LOCK = threading.RLock()


# ============================================================
# CORE HELPERS
# ============================================================

def _get_path(file_path: str | Path) -> Path:
    if not file_path or not str(file_path).strip():
        raise ValueError("Excel file path cannot be empty.")

    return Path(file_path).expanduser().resolve()


def _validate_extension(path: Path) -> None:
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            "Only .xlsx and .xlsm files are supported."
        )


def _validate_excel_archive(file_path: Path) -> None:
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    if not file_path.is_file():
        raise ValueError(f"Path is not a file: {file_path}")

    if file_path.stat().st_size == 0:
        raise ValueError(f"File is empty: {file_path}")

    try:
        with zipfile.ZipFile(file_path, "r") as archive:
            names = set(archive.namelist())

            required = {
                "[Content_Types].xml",
                "xl/workbook.xml",
            }

            missing = required - names

            if missing:
                raise ValueError(
                    f"Invalid Excel archive. Missing: {missing}"
                )

            damaged_member = archive.testzip()

            if damaged_member is not None:
                raise ValueError(
                    f"Damaged ZIP member: {damaged_member}"
                )

    except zipfile.BadZipFile as exc:
        raise ValueError(
            f"Excel file is corrupted or incomplete: {file_path}"
        ) from exc

    except (EOFError, OSError) as exc:
        raise ValueError(
            f"Excel file cannot be read completely: {file_path}"
        ) from exc


def _load_excel(
    file_path: str | Path,
    data_only: bool = False,
):
    path = _get_path(file_path)
    _validate_extension(path)

    last_error: Optional[Exception] = None

    for attempt in range(1, LOAD_RETRIES + 1):
        try:
            _validate_excel_archive(path)

            return load_workbook(
                filename=path,
                data_only=data_only,
                keep_vba=path.suffix.lower() == ".xlsm",
                read_only=False,
                keep_links=True,
            )

        except (ValueError, OSError, EOFError, zipfile.BadZipFile) as exc:
            last_error = exc

            if attempt < LOAD_RETRIES:
                time.sleep(LOAD_RETRY_DELAY * attempt)

    logger.exception(
        "Could not load Excel workbook: %s",
        path,
        exc_info=last_error,
    )

    if last_error:
        raise last_error

    raise RuntimeError("Unknown Excel loading error.")


def _save_workbook(workbook, file_path: str | Path) -> str:
    path = _get_path(file_path)
    _validate_extension(path)

    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path: Optional[Path] = None

    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{path.stem}_",
            suffix=path.suffix,
            dir=str(path.parent),
        )

        os.close(fd)
        temp_path = Path(temp_name)

        workbook.save(temp_path)

        # Saqlangan vaqtinchalik faylni tekshirish.
        _validate_excel_archive(temp_path)

        # Shu disk ichida atomik almashtirish.
        os.replace(temp_path, path)

        logger.info("Workbook saved: %s", path)

        return str(path)

    except Exception:
        logger.exception("Excel save failed: %s", path)
        raise

    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                logger.warning(
                    "Could not delete temporary file: %s",
                    temp_path,
                )


def _get_sheet(workbook, sheet_name: Optional[str] = None):
    if sheet_name:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(
                f"Worksheet '{sheet_name}' does not exist."
            )

        return workbook[sheet_name]

    return workbook.active


def _iter_range(ws, cell_range: str):
    if not cell_range:
        raise ValueError("Cell range cannot be empty.")

    min_col, min_row, max_col, max_row = range_boundaries(
        cell_range
    )

    if None in (min_col, min_row, max_col, max_row):
        raise ValueError(f"Invalid cell range: {cell_range}")

    return ws.iter_rows(
        min_row=min_row,
        max_row=max_row,
        min_col=min_col,
        max_col=max_col,
    )


def _get_cells(ws, cell_range: str) -> list[list[Cell]]:
    return [
        list(row)
        for row in _iter_range(ws, cell_range)
    ]


def _cell_value(value: Any) -> Any:
    if value is None:
        return None

    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except (ValueError, TypeError):
            pass

    if isinstance(value, (str, int, float, bool)):
        return value

    return str(value)


def _json_data(data: str) -> Any:
    try:
        return json.loads(data)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON input: {exc}"
        ) from exc


def _json_result(data: Any) -> str:
    return json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        default=str,
    )


def _hex_color(value: str, default: str = "000000") -> str:
    color = (value or default).strip().replace("#", "").upper()

    if len(color) not in (6, 8):
        raise ValueError(
            f"Invalid HEX color: {value}"
        )

    if not re.fullmatch(r"[0-9A-F]+", color):
        raise ValueError(
            f"Invalid HEX color: {value}"
        )

    return color


def _validate_range(cell_range: str) -> None:
    if not cell_range:
        raise ValueError("Cell range cannot be empty.")

    try:
        range_boundaries(cell_range)
    except Exception as exc:
        raise ValueError(
            f"Invalid Excel range: {cell_range}"
        ) from exc


def _close_workbook(workbook) -> None:
    try:
        workbook.close()
    except Exception:
        logger.exception("Could not close workbook.")


async def _run(func: Callable, *args, **kwargs):
    """
    Blocking Excel operations are executed in a worker thread.
    All operations in this module are serialized.
    """

    def locked_operation():
        with _EXCEL_OPERATION_LOCK:
            return func(*args, **kwargs)

    return await asyncio.to_thread(locked_operation)


def _edit_workbook(file_path: str, callback: Callable, data_only=False):
    """
    Common safe edit lifecycle.
    Workbook always closes, including when callback/save fails.
    """

    workbook = _load_excel(
        file_path,
        data_only=data_only,
    )

    try:
        result = callback(workbook)
        _save_workbook(workbook, file_path)
        return result

    finally:
        _close_workbook(workbook)


def _read_workbook(file_path: str, callback: Callable, data_only=False):
    workbook = _load_excel(
        file_path,
        data_only=data_only,
    )

    try:
        return callback(workbook)

    finally:
        _close_workbook(workbook)


# ============================================================
# 1. FILE MANAGEMENT
# ============================================================

@tool
async def excel_create_file(
    file_path: str,
    sheet_name: str = "Sheet1",
) -> str:
    """Create a new Excel workbook."""

    def operation():
        path = _get_path(file_path)
        _validate_extension(path)

        if path.exists():
            raise FileExistsError(str(path))

        if not sheet_name.strip():
            raise ValueError("Sheet name cannot be empty.")

        path.parent.mkdir(parents=True, exist_ok=True)

        workbook = Workbook()

        try:
            workbook.active.title = sheet_name
            _save_workbook(workbook, path)
        finally:
            _close_workbook(workbook)

        return f"Excel file created: {path}"

    return await _run(operation)


@tool
async def excel_copy_file(
    source_path: str,
    destination_path: str,
) -> str:
    """Copy an Excel workbook safely."""

    def operation():
        source = _get_path(source_path)
        destination = _get_path(destination_path)

        _validate_extension(source)
        _validate_extension(destination)
        _validate_excel_archive(source)

        if source == destination:
            raise ValueError("Source and destination are identical.")

        destination.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temp_path = None

        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{destination.stem}_",
                suffix=destination.suffix,
                dir=str(destination.parent),
            )

            os.close(fd)
            temp_path = Path(temp_name)

            shutil.copy2(source, temp_path)
            _validate_excel_archive(temp_path)

            os.replace(temp_path, destination)

        finally:
            if temp_path and temp_path.exists():
                temp_path.unlink(missing_ok=True)

        return f"Excel file copied: {destination}"

    return await _run(operation)


@tool
async def excel_delete_file(file_path: str) -> str:
    """Delete an Excel file. Only use when explicitly requested."""

    def operation():
        path = _get_path(file_path)
        _validate_extension(path)

        if not path.exists():
            raise FileNotFoundError(str(path))

        path.unlink()

        return f"Excel file deleted: {path}"

    return await _run(operation)


@tool
async def excel_file_info(file_path: str) -> str:
    """Get file metadata and worksheet dimensions."""

    def operation():
        path = _get_path(file_path)

        def read(wb):
            return {
                "file": str(path),
                "size_bytes": path.stat().st_size,
                "sheets": [
                    {
                        "name": ws.title,
                        "rows": ws.max_row,
                        "columns": ws.max_column,
                        "dimensions": ws.calculate_dimension(),
                        "state": ws.sheet_state,
                    }
                    for ws in wb.worksheets
                ],
            }

        return _json_result(_read_workbook(str(path), read))

    return await _run(operation)


# ============================================================
# 2. SHEET MANAGEMENT
# ============================================================

@tool
async def excel_list_sheets(file_path: str) -> str:
    """List worksheet names."""

    def operation():
        result = _read_workbook(
            file_path,
            lambda wb: wb.sheetnames,
        )
        return _json_result(result)

    return await _run(operation)


@tool
async def excel_create_sheet(
    file_path: str,
    sheet_name: str,
) -> str:
    """Create a worksheet."""

    def operation():
        if not sheet_name.strip():
            raise ValueError("Sheet name cannot be empty.")

        def edit(wb):
            if sheet_name in wb.sheetnames:
                raise ValueError("Sheet already exists.")

            wb.create_sheet(sheet_name)
            return f"Sheet created: {sheet_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_delete_sheet(
    file_path: str,
    sheet_name: str,
) -> str:
    """Delete a worksheet."""

    def operation():
        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            if len(wb.sheetnames) <= 1:
                raise ValueError(
                    "Cannot delete the last worksheet."
                )

            del wb[sheet_name]
            return f"Sheet deleted: {sheet_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_rename_sheet(
    file_path: str,
    old_name: str,
    new_name: str,
) -> str:
    """Rename a worksheet."""

    def operation():
        def edit(wb):
            if old_name not in wb.sheetnames:
                raise ValueError("Old sheet not found.")

            if new_name in wb.sheetnames:
                raise ValueError("New sheet name already exists.")

            if not new_name.strip() or len(new_name) > 31:
                raise ValueError(
                    "Excel sheet name must contain 1-31 characters."
                )

            if any(char in new_name for char in r'[]:*?/\\'):
                raise ValueError("Invalid worksheet name.")

            wb[old_name].title = new_name
            return f"Sheet renamed: {old_name} -> {new_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 3. READ EXCEL DATA
# ============================================================

@tool
async def excel_read_data(
    file_path: str,
    sheet_name: str = "",
    start_cell: str = "A1",
    end_cell: str = "",
    max_rows: int = 200,
    max_columns: int = 30,
    data_only: bool = False,
) -> str:
    """Read worksheet data. data_only=True reads cached formula results."""

    def operation():
        if max_rows < 1 or max_columns < 1:
            raise ValueError("max_rows and max_columns must be positive.")

        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)
            start = ws[start_cell]

            if end_cell:
                _validate_range(f"{start_cell}:{end_cell}")
                cells = ws[f"{start_cell}:{end_cell}"]
            else:
                max_row = min(
                    ws.max_row,
                    start.row + max_rows - 1,
                )

                max_col = min(
                    ws.max_column,
                    start.column + max_columns - 1,
                )

                cells = ws.iter_rows(
                    min_row=start.row,
                    max_row=max_row,
                    min_col=start.column,
                    max_col=max_col,
                )

            return [
                [_cell_value(cell.value) for cell in row]
                for row in cells
            ]

        return _json_result(
            _read_workbook(
                file_path,
                read,
                data_only=data_only,
            )
        )

    return await _run(operation)


@tool
async def excel_read_cell(
    file_path: str,
    cell_address: str,
    sheet_name: str = "",
    data_only: bool = False,
) -> str:
    """Read a cell value or formula."""

    def operation():
        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)
            cell = ws[cell_address]

            return {
                "cell": cell_address,
                "value": _cell_value(cell.value),
                "data_type": cell.data_type,
                "number_format": cell.number_format,
            }

        return _json_result(
            _read_workbook(
                file_path,
                read,
                data_only=data_only,
            )
        )

    return await _run(operation)


@tool
async def excel_search_value(
    file_path: str,
    search_text: str,
    sheet_name: str = "",
    match_case: bool = False,
) -> str:
    """Search for text or values in a workbook."""

    def operation():
        def read(wb):
            sheets = (
                [wb[sheet_name]]
                if sheet_name
                else wb.worksheets
            )

            results = []

            for ws in sheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if cell.value is None:
                            continue

                        value = str(cell.value)

                        found = (
                            search_text in value
                            if match_case
                            else search_text.casefold() in value.casefold()
                        )

                        if found:
                            results.append({
                                "sheet": ws.title,
                                "cell": cell.coordinate,
                                "value": value,
                            })

            return results

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


# ============================================================
# 4. WRITE AND UPDATE DATA
# ============================================================

@tool
async def excel_write_cell(
    file_path: str,
    cell_address: str,
    value: str,
    sheet_name: str = "",
) -> str:
    """Write text, numbers or formulas into a cell."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws[cell_address] = value
            return f"Value written to {cell_address}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_write_range(
    file_path: str,
    start_cell: str,
    data_json: str,
    sheet_name: str = "",
) -> str:
    """Write a 2D JSON array into Excel."""

    def operation():
        data = _json_data(data_json)

        if not isinstance(data, list):
            raise ValueError("Input must be a JSON list.")

        if any(not isinstance(row, list) for row in data):
            raise ValueError("Every row must be a JSON list.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            start = ws[start_cell]

            for row_index, row in enumerate(data):
                for col_index, value in enumerate(row):
                    ws.cell(
                        row=start.row + row_index,
                        column=start.column + col_index,
                        value=value,
                    )

            return f"Written {len(data)} rows starting at {start_cell}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_append_row(
    file_path: str,
    data_json: str,
    sheet_name: str = "",
) -> str:
    """Append a row to the worksheet."""

    def operation():
        data = _json_data(data_json)

        if not isinstance(data, list):
            raise ValueError("data_json must contain a JSON list.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.append(data)
            return f"New row appended at row {ws.max_row}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_insert_rows(
    file_path: str,
    row_index: int,
    amount: int = 1,
    sheet_name: str = "",
) -> str:
    """Insert rows."""

    def operation():
        if row_index < 1 or amount < 1:
            raise ValueError("Invalid row index or amount.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.insert_rows(row_index, amount)
            return f"Inserted {amount} row(s) at {row_index}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_delete_rows(
    file_path: str,
    row_index: int,
    amount: int = 1,
    sheet_name: str = "",
) -> str:
    """Delete rows."""

    def operation():
        if row_index < 1 or amount < 1:
            raise ValueError("Invalid row index or amount.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.delete_rows(row_index, amount)
            return f"Deleted {amount} row(s) from {row_index}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_insert_columns(
    file_path: str,
    column_index: int,
    amount: int = 1,
    sheet_name: str = "",
) -> str:
    """Insert columns."""

    def operation():
        if column_index < 1 or amount < 1:
            raise ValueError("Invalid column index or amount.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.insert_cols(column_index, amount)
            return f"Inserted {amount} column(s)."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_delete_columns(
    file_path: str,
    column_index: int,
    amount: int = 1,
    sheet_name: str = "",
) -> str:
    """Delete columns."""

    def operation():
        if column_index < 1 or amount < 1:
            raise ValueError("Invalid column index or amount.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.delete_cols(column_index, amount)
            return f"Deleted {amount} column(s)."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_replace_value(
    file_path: str,
    old_value: str,
    new_value: str,
    sheet_name: str = "",
) -> str:
    """Find and replace text values."""

    def operation():
        def edit(wb):
            sheets = (
                [wb[sheet_name]]
                if sheet_name
                else wb.worksheets
            )

            count = 0

            for ws in sheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if (
                            isinstance(cell.value, str)
                            and old_value in cell.value
                        ):
                            cell.value = cell.value.replace(
                                old_value,
                                new_value,
                            )
                            count += 1

            return f"Replaced text in {count} cell(s)."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 5. FORMATTING
# ============================================================

@tool
async def excel_format_cell(
    file_path: str,
    cell_range: str,
    bold: bool = False,
    italic: bool = False,
    font_size: int = 11,
    font_color: str = "000000",
    background_color: str = "",
    horizontal_alignment: str = "left",
    vertical_alignment: str = "center",
    wrap_text: bool = False,
    sheet_name: str = "",
) -> str:
    """Format a cell range."""

    def operation():
        _validate_range(cell_range)

        if font_size < 1:
            raise ValueError("Font size must be positive.")

        font_hex = _hex_color(font_color)

        fill = None

        if background_color:
            fill = PatternFill(
                fill_type="solid",
                fgColor=_hex_color(background_color),
            )

        font = Font(
            bold=bold,
            italic=italic,
            size=font_size,
            color=font_hex,
        )

        alignment = Alignment(
            horizontal=horizontal_alignment,
            vertical=vertical_alignment,
            wrap_text=wrap_text,
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            for row in _iter_range(ws, cell_range):
                for cell in row:
                    cell.font = copy(font)
                    cell.alignment = copy(alignment)

                    if fill:
                        cell.fill = copy(fill)

            return f"Formatting applied to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_border(
    file_path: str,
    cell_range: str,
    color: str = "000000",
    style: str = "thin",
    sheet_name: str = "",
) -> str:
    """Apply borders to cells."""

    def operation():
        allowed_styles = {
            "dashDot", "dashDotDot", "dashed", "dotted",
            "double", "hair", "medium", "mediumDashDot",
            "mediumDashDotDot", "mediumDashed", "slantDashDot",
            "thick", "thin", "none",
        }

        if style not in allowed_styles:
            raise ValueError("Invalid border style.")

        side = Side(
            style=style,
            color=_hex_color(color),
        )

        border = Border(
            left=side,
            right=side,
            top=side,
            bottom=side,
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            for row in _iter_range(ws, cell_range):
                for cell in row:
                    cell.border = copy(border)

            return f"Border applied to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_number_format(
    file_path: str,
    cell_range: str,
    number_format: str,
    sheet_name: str = "",
) -> str:
    """Set Excel number format."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            for row in _iter_range(ws, cell_range):
                for cell in row:
                    cell.number_format = number_format

            return f"Number format applied: {number_format}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_column_width(
    file_path: str,
    column: str,
    width: float,
    sheet_name: str = "",
) -> str:
    """Set column width."""

    def operation():
        if width <= 0:
            raise ValueError("Column width must be positive.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.column_dimensions[column.upper()].width = width
            return f"Column {column} width set to {width}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_row_height(
    file_path: str,
    row_number: int,
    height: float,
    sheet_name: str = "",
) -> str:
    """Set row height."""

    def operation():
        if row_number < 1 or height <= 0:
            raise ValueError("Invalid row number or height.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.row_dimensions[row_number].height = height
            return f"Row {row_number} height set to {height}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 6. TABLE MANAGEMENT
# ============================================================

@tool
async def excel_create_table(
    file_path: str,
    table_name: str,
    cell_range: str,
    sheet_name: str = "",
    style_name: str = "TableStyleMedium2",
) -> str:
    """Create an Excel table."""

    def operation():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
            raise ValueError("Invalid table name.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            if table_name in ws.tables:
                raise ValueError("Table already exists.")

            table = Table(
                displayName=table_name,
                ref=cell_range,
            )

            table.tableStyleInfo = TableStyleInfo(
                name=style_name,
                showFirstColumn=False,
                showLastColumn=False,
                showRowStripes=True,
                showColumnStripes=False,
            )

            ws.add_table(table)

            return f"Excel table created: {table_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_auto_filter(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Enable worksheet autofilter."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.auto_filter.ref = cell_range
            return f"Autofilter enabled: {cell_range}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_sort_data(
    file_path: str,
    cell_range: str,
    sort_column: int = 1,
    descending: bool = False,
    sheet_name: str = "",
) -> str:
    """Sort data rows. First row is treated as a header."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            rows = _get_cells(ws, cell_range)

            if len(rows) < 2:
                return "Not enough rows to sort."

            if sort_column < 1 or sort_column > len(rows[0]):
                raise ValueError("Invalid sort_column.")

            header = rows[0]
            data = rows[1:]
            index = sort_column - 1

            data.sort(
                key=lambda row: (
                    row[index].value is None,
                    str(row[index].value).casefold()
                    if row[index].value is not None
                    else "",
                ),
                reverse=descending,
            )

            start_row = header[0].row
            start_col = header[0].column

            for row_index, row in enumerate([header] + data):
                for col_index, cell in enumerate(row):
                    ws.cell(
                        row=start_row + row_index,
                        column=start_col + col_index,
                    ).value = cell.value

            return f"Sorted range {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 7. SHEET LAYOUT
# ============================================================

@tool
async def excel_merge_cells(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Merge cells."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.merge_cells(cell_range)
            return f"Merged cells: {cell_range}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_unmerge_cells(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Unmerge cells."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.unmerge_cells(cell_range)
            return f"Unmerged cells: {cell_range}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_freeze_panes(
    file_path: str,
    cell_address: str = "A2",
    sheet_name: str = "",
) -> str:
    """Set freeze panes."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.freeze_panes = cell_address
            return f"Freeze panes set to {cell_address}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_sheet_visibility(
    file_path: str,
    sheet_name: str,
    visible: bool = True,
) -> str:
    """Show or hide a worksheet."""

    def operation():
        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            ws = wb[sheet_name]
            ws.sheet_state = "visible" if visible else "hidden"

            if not visible and not any(
                sheet.sheet_state == "visible"
                for sheet in wb.worksheets
            ):
                raise ValueError(
                    "At least one worksheet must remain visible."
                )

            return f"Sheet visibility updated: {sheet_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 8. CHARTS
# ============================================================

@tool
async def excel_create_chart(
    file_path: str,
    chart_type: str,
    data_range: str,
    categories_range: str,
    anchor: str = "E2",
    title: str = "Excel Chart",
    sheet_name: str = "",
) -> str:
    """Create bar, line or pie chart."""

    def operation():
        chart_classes = {
            "bar": BarChart,
            "line": LineChart,
            "pie": PieChart,
        }

        normalized = chart_type.casefold()

        if normalized not in chart_classes:
            raise ValueError("Supported types: bar, line, pie.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            min_col, min_row, max_col, max_row = range_boundaries(
                data_range
            )

            chart = chart_classes[normalized]()
            chart.title = title

            data = Reference(
                ws,
                min_col=min_col,
                min_row=min_row,
                max_col=max_col,
                max_row=max_row,
            )

            c_min_col, c_min_row, c_max_col, c_max_row = (
                range_boundaries(categories_range)
            )

            categories = Reference(
                ws,
                min_col=c_min_col,
                min_row=c_min_row,
                max_col=c_max_col,
                max_row=c_max_row,
            )

            chart.add_data(
                data,
                titles_from_data=True,
            )

            chart.set_categories(categories)

            if normalized == "bar":
                chart.style = 10
                chart.height = 10
                chart.width = 18

            ws.add_chart(chart, anchor)

            return f"{normalized} chart created at {anchor}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 9. FINAL OPERATIONS
# ============================================================

@tool
async def excel_save_file(file_path: str) -> str:
    """Open and save a workbook."""

    def operation():
        def edit(wb):
            return f"Excel workbook saved: {file_path}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_export_csv(
    file_path: str,
    output_path: str,
    sheet_name: str = "",
) -> str:
    """Export a worksheet to CSV."""

    def operation():
        output = _get_path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)

        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)

            fd, temp_name = tempfile.mkstemp(
                prefix=f".{output.stem}_",
                suffix=".csv",
                dir=str(output.parent),
            )

            os.close(fd)
            temp_path = Path(temp_name)

            try:
                with temp_path.open(
                    "w",
                    encoding="utf-8-sig",
                    newline="",
                ) as file:
                    writer = csv.writer(file)

                    for row in ws.iter_rows(values_only=True):
                        writer.writerow(row)

                os.replace(temp_path, output)

            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)

            return f"CSV exported: {output}"

        return _read_workbook(file_path, read)

    return await _run(operation)


@tool
async def excel_get_statistics(
    file_path: str,
    sheet_name: str = "",
    column: str = "A",
) -> str:
    """Calculate statistics for numeric values in a column."""

    def operation():
        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)
            values = []

            for row in ws[column]:
                value = row.value

                if (
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                ):
                    values.append(value)

            if not values:
                return {"message": "No numeric values found."}

            return {
                "column": column,
                "count": len(values),
                "sum": sum(values),
                "average": sum(values) / len(values),
                "minimum": min(values),
                "maximum": max(values),
            }

        return _json_result(
            _read_workbook(
                file_path,
                read,
                data_only=True,
            )
        )

    return await _run(operation)


# ============================================================
# 10. WORKBOOK PROPERTIES
# ============================================================

@tool
async def excel_get_workbook_properties(file_path: str) -> str:
    """Get workbook metadata."""

    def operation():
        def read(wb):
            p = wb.properties

            return {
                "title": p.title,
                "subject": p.subject,
                "creator": p.creator,
                "description": p.description,
                "keywords": p.keywords,
                "category": p.category,
                "identifier": p.identifier,
                "language": p.language,
                "created": str(p.created),
                "modified": str(p.modified),
                "last_modified_by": p.lastModifiedBy,
            }

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_set_workbook_properties(
    file_path: str,
    title: str = "",
    subject: str = "",
    creator: str = "",
    description: str = "",
    keywords: str = "",
    category: str = "",
) -> str:
    """Update workbook metadata."""

    def operation():
        def edit(wb):
            p = wb.properties

            values = {
                "title": title,
                "subject": subject,
                "creator": creator,
                "description": description,
                "keywords": keywords,
                "category": category,
            }

            for key, value in values.items():
                if value:
                    setattr(p, key, value)

            return "Workbook properties updated."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_active_sheet(
    file_path: str,
    sheet_name: str,
) -> str:
    """Set active worksheet."""

    def operation():
        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            wb.active = wb.sheetnames.index(sheet_name)
            return f"Active sheet: {sheet_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_copy_sheet(
    file_path: str,
    source_sheet: str,
    new_sheet_name: str,
) -> str:
    """Duplicate a worksheet."""

    def operation():
        def edit(wb):
            if source_sheet not in wb.sheetnames:
                raise ValueError("Source sheet not found.")

            if new_sheet_name in wb.sheetnames:
                raise ValueError("Target sheet already exists.")

            new_ws = wb.copy_worksheet(wb[source_sheet])
            new_ws.title = new_sheet_name

            return f"Sheet copied: {source_sheet} -> {new_sheet_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_move_sheet(
    file_path: str,
    sheet_name: str,
    offset: int,
) -> str:
    """Move a worksheet by relative position."""

    def operation():
        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            ws = wb[sheet_name]
            old_index = wb.worksheets.index(ws)
            new_index = old_index + offset

            if not 0 <= new_index < len(wb.worksheets):
                raise ValueError("Target sheet position is out of range.")

            wb.move_sheet(ws, offset=offset)

            return f"Sheet moved from {old_index} to {new_index}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_sheet_tab_color(
    file_path: str,
    sheet_name: str,
    color: str,
) -> str:
    """Set worksheet tab color."""

    def operation():
        hex_color = _hex_color(color)

        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            wb[sheet_name].sheet_properties.tabColor = hex_color
            return f"Tab color updated for {sheet_name}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_zoom(
    file_path: str,
    zoom: int = 100,
    sheet_name: str = "",
) -> str:
    """Set worksheet zoom."""

    def operation():
        if not 10 <= zoom <= 400:
            raise ValueError("Zoom must be between 10 and 400.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.sheet_view.zoomScale = zoom
            return f"Zoom set to {zoom}%."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 11. ROW AND COLUMN MANAGEMENT
# ============================================================

@tool
async def excel_hide_rows(
    file_path: str,
    start_row: int,
    end_row: int,
    hidden: bool = True,
    sheet_name: str = "",
) -> str:
    """Hide or unhide rows."""

    def operation():
        if start_row < 1 or end_row < start_row:
            raise ValueError("Invalid row range.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            for row_number in range(start_row, end_row + 1):
                ws.row_dimensions[row_number].hidden = hidden

            return f"Rows {start_row}:{end_row} hidden={hidden}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_hide_columns(
    file_path: str,
    start_column: str,
    end_column: str,
    hidden: bool = True,
    sheet_name: str = "",
) -> str:
    """Hide or unhide columns."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            start = ws[f"{start_column}1"].column
            end = ws[f"{end_column}1"].column

            if end < start:
                raise ValueError("Invalid column range.")

            for index in range(start, end + 1):
                letter = get_column_letter(index)
                ws.column_dimensions[letter].hidden = hidden

            return (
                f"Columns {start_column}:{end_column} "
                f"hidden={hidden}."
            )

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_auto_adjust_columns(
    file_path: str,
    sheet_name: str = "",
    min_width: float = 8,
    max_width: float = 50,
) -> str:
    """Automatically adjust column widths."""

    def operation():
        if min_width <= 0 or max_width < min_width:
            raise ValueError("Invalid width limits.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            for column_cells in ws.iter_cols():
                if not column_cells:
                    continue

                column_index = column_cells[0].column
                letter = get_column_letter(column_index)

                max_length = max(
                    (
                        len(str(cell.value))
                        for cell in column_cells
                        if cell.value is not None
                    ),
                    default=0,
                )

                ws.column_dimensions[letter].width = min(
                    max(min_width, max_length + 2),
                    max_width,
                )

            return "Column widths automatically adjusted."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_group_rows(
    file_path: str,
    start_row: int,
    end_row: int,
    hidden: bool = False,
    sheet_name: str = "",
) -> str:
    """Group rows."""

    def operation():
        if start_row < 1 or end_row < start_row:
            raise ValueError("Invalid row range.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.row_dimensions.group(
                start_row,
                end_row,
                hidden=hidden,
            )
            return f"Rows {start_row}:{end_row} grouped."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_group_columns(
    file_path: str,
    start_column: str,
    end_column: str,
    hidden: bool = False,
    sheet_name: str = "",
) -> str:
    """Group columns."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            start = ws[f"{start_column}1"].column
            end = ws[f"{end_column}1"].column

            if end < start:
                raise ValueError("Invalid column range.")

            ws.column_dimensions.group(
                start_column,
                end_column,
                hidden=hidden,
            )

            return f"Columns {start_column}:{end_column} grouped."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 12. CONDITIONAL FORMATTING
# ============================================================

@tool
async def excel_add_color_scale(
    file_path: str,
    cell_range: str,
    min_color: str = "F8696B",
    mid_color: str = "FFEB84",
    max_color: str = "63BE7B",
    sheet_name: str = "",
) -> str:
    """Add a three-color conditional formatting scale."""

    def operation():
        rule = ColorScaleRule(
            start_type="min",
            start_color=_hex_color(min_color),
            mid_type="percentile",
            mid_value=50,
            mid_color=_hex_color(mid_color),
            end_type="max",
            end_color=_hex_color(max_color),
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.conditional_formatting.add(cell_range, rule)
            return f"Color scale added to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_add_conditional_rule(
    file_path: str,
    cell_range: str,
    operator: str,
    formula_value: str,
    fill_color: str = "FFFF00",
    font_color: str = "000000",
    sheet_name: str = "",
) -> str:
    """Add conditional formatting based on cell values."""

    def operation():
        allowed = {
            "greaterThan",
            "lessThan",
            "equal",
            "notEqual",
            "greaterThanOrEqual",
            "lessThanOrEqual",
            "between",
            "notBetween",
        }

        if operator not in allowed:
            raise ValueError("Unsupported conditional operator.")

        formulas = [
            item.strip()
            for item in formula_value.split(",")
        ]

        if operator in ("between", "notBetween"):
            if len(formulas) != 2:
                raise ValueError(
                    "Between operators require two values."
                )
        elif len(formulas) != 1:
            raise ValueError(
                "This operator requires one value."
            )

        rule = CellIsRule(
            operator=operator,
            formula=formulas,
            fill=PatternFill(
                fill_type="solid",
                fgColor=_hex_color(fill_color),
            ),
            font=Font(
                color=_hex_color(font_color),
            ),
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.conditional_formatting.add(cell_range, rule)
            return f"Conditional rule added to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_add_formula_conditional_rule(
    file_path: str,
    cell_range: str,
    formula: str,
    fill_color: str = "FFFF00",
    sheet_name: str = "",
) -> str:
    """Add formula-based conditional formatting."""

    def operation():
        if not formula.strip():
            raise ValueError("Formula is required.")

        rule = FormulaRule(
            formula=[formula],
            fill=PatternFill(
                fill_type="solid",
                fgColor=_hex_color(fill_color),
            ),
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.conditional_formatting.add(cell_range, rule)
            return "Formula-based conditional formatting added."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 13. DATA VALIDATION AND DROPDOWNS
# ============================================================

@tool
async def excel_add_dropdown(
    file_path: str,
    cell_range: str,
    options_json: str,
    allow_blank: bool = True,
    sheet_name: str = "",
) -> str:
    """Create a dropdown list."""

    def operation():
        options = _json_data(options_json)

        if not isinstance(options, list) or not options:
            raise ValueError("Provide a non-empty JSON list.")

        if any(not isinstance(item, str) for item in options):
            raise ValueError("All dropdown options must be strings.")

        if any("," in item for item in options):
            raise ValueError(
                "Options cannot contain commas in inline dropdowns."
            )

        source = ",".join(options)

        if len(source) > 250:
            raise ValueError(
                "Dropdown source exceeds Excel inline limit."
            )

        validation = DataValidation(
            type="list",
            formula1=f'"{source}"',
            allow_blank=allow_blank,
        )

        validation.error = "Please select a valid option."
        validation.errorTitle = "Invalid selection"
        validation.prompt = "Select an option from the dropdown."
        validation.promptTitle = "Dropdown"

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.add_data_validation(validation)
            validation.add(cell_range)
            return f"Dropdown added to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_add_numeric_validation(
    file_path: str,
    cell_range: str,
    validation_type: str = "decimal",
    operator: str = "between",
    minimum: float = 0,
    maximum: float = 100,
    sheet_name: str = "",
) -> str:
    """Restrict cell input to a numeric range."""

    def operation():
        if validation_type not in ("whole", "decimal"):
            raise ValueError("Type must be whole or decimal.")

        if minimum > maximum:
            raise ValueError("Minimum cannot exceed maximum.")

        allowed = {
            "between", "notBetween", "equal", "notEqual",
            "greaterThan", "lessThan",
            "greaterThanOrEqual", "lessThanOrEqual",
        }

        if operator not in allowed:
            raise ValueError("Invalid validation operator.")

        validation = DataValidation(
            type=validation_type,
            operator=operator,
            formula1=minimum,
            formula2=maximum,
            allow_blank=True,
        )

        validation.error = "Invalid numeric value."
        validation.errorTitle = "Validation error"

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.add_data_validation(validation)
            validation.add(cell_range)
            return f"Numeric validation added to {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_remove_data_validations(
    file_path: str,
    sheet_name: str = "",
) -> str:
    """Remove all data validation rules."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            count = len(ws.data_validations.dataValidation)
            ws.data_validations.dataValidation = []

            return f"Removed {count} validation rules."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 14. HYPERLINKS AND COMMENTS
# ============================================================

@tool
async def excel_set_hyperlink(
    file_path: str,
    cell_address: str,
    url: str,
    display_text: str = "",
    sheet_name: str = "",
) -> str:
    """Insert an HTTP, HTTPS or mailto hyperlink."""

    def operation():
        if not url.startswith(("https://", "http://", "mailto:")):
            raise ValueError("Only HTTP, HTTPS and mailto links are allowed.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            cell = ws[cell_address]

            if display_text:
                cell.value = display_text
            elif cell.value is None:
                cell.value = url

            cell.hyperlink = url
            cell.style = "Hyperlink"

            return f"Hyperlink added to {cell_address}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_add_comment(
    file_path: str,
    cell_address: str,
    comment_text: str,
    author: str = "AI Agent",
    sheet_name: str = "",
) -> str:
    """Add a comment to a cell."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws[cell_address].comment = Comment(
                comment_text,
                author,
            )
            return f"Comment added to {cell_address}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_remove_comments(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Remove comments from a range."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            count = 0

            for row in _iter_range(ws, cell_range):
                for cell in row:
                    if cell.comment:
                        cell.comment = None
                        count += 1

            return f"Removed {count} comments."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 15. NAMED RANGES
# ============================================================

@tool
async def excel_create_named_range(
    file_path: str,
    range_name: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Create a workbook-level named range."""

    def operation():
        if not re.fullmatch(
            r"[A-Za-z_\\][A-Za-z0-9_.\\]*",
            range_name,
        ):
            raise ValueError("Invalid named range identifier.")

        if range_name.upper() in {"R", "C", "TRUE", "FALSE"}:
            raise ValueError("Reserved named range.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            if range_name in wb.defined_names:
                raise ValueError("Named range already exists.")

            min_col, min_row, max_col, max_row = range_boundaries(
                cell_range
            )

            if None in (min_col, min_row, max_col, max_row):
                raise ValueError("Invalid named range address.")

            sheet_quoted = "'" + ws.title.replace("'", "''") + "'"

            reference = (
                f"{sheet_quoted}!$"
                f"{get_column_letter(min_col)}${min_row}:$"
                f"{get_column_letter(max_col)}${max_row}"
            )

            defined_name = DefinedName(
                range_name,
                attr_text=reference,
            )

            wb.defined_names.add(defined_name)

            return (
                f"Named range created: "
                f"{range_name} = {reference}"
            )

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_list_named_ranges(file_path: str) -> str:
    """List named ranges."""

    def operation():
        def read(wb):
            return {
                name: item.attr_text
                for name, item in wb.defined_names.items()
            }

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_delete_named_range(
    file_path: str,
    range_name: str,
) -> str:
    """Delete a named range."""

    def operation():
        def edit(wb):
            if range_name not in wb.defined_names:
                raise ValueError("Named range not found.")

            del wb.defined_names[range_name]
            return f"Named range deleted: {range_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 16. DATA CLEANING
# ============================================================

@tool
async def excel_remove_duplicate_rows(
    file_path: str,
    cell_range: str,
    keep: str = "first",
    sheet_name: str = "",
) -> str:
    """Remove duplicate rows. First row is treated as a header."""

    def operation():
        if keep not in ("first", "last"):
            raise ValueError("keep must be first or last.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            rows = _get_cells(ws, cell_range)

            if len(rows) <= 2:
                return "Not enough data rows."

            header = rows[0]
            data = rows[1:]

            def row_key(row):
                return tuple(
                    repr(cell.value)
                    for cell in row
                )

            seen = set()
            unique_rows = []

            iterable = (
                data
                if keep == "first"
                else list(reversed(data))
            )

            for row in iterable:
                key = row_key(row)

                if key not in seen:
                    seen.add(key)
                    unique_rows.append(row)

            if keep == "last":
                unique_rows.reverse()

            start_row = header[0].row
            start_col = header[0].column
            width = len(header)
            end_row = rows[-1][0].row

            for row_number in range(start_row + 1, end_row + 1):
                for col_number in range(start_col, start_col + width):
                    ws.cell(
                        row=row_number,
                        column=col_number,
                    ).value = None

            for row_index, row in enumerate(
                unique_rows,
                start=start_row + 1,
            ):
                for col_index, cell in enumerate(row):
                    ws.cell(
                        row=row_index,
                        column=start_col + col_index,
                    ).value = cell.value

            removed = len(data) - len(unique_rows)

            return f"Removed {removed} duplicate rows."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_remove_empty_rows(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """Remove completely empty rows in a range."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            rows = _get_cells(ws, cell_range)

            empty_rows = [
                row[0].row
                for row in rows
                if all(cell.value is None for cell in row)
            ]

            for row_number in reversed(empty_rows):
                ws.delete_rows(row_number, 1)

            return f"Removed {len(empty_rows)} empty rows."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_clear_range(
    file_path: str,
    cell_range: str,
    clear_values: bool = True,
    clear_styles: bool = False,
    clear_comments: bool = False,
    sheet_name: str = "",
) -> str:
    """Clear cell values, styles and/or comments."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            count = 0

            for row in _iter_range(ws, cell_range):
                for cell in row:
                    if clear_values:
                        cell.value = None

                    if clear_styles:
                        cell._style = None
                        cell.number_format = "General"

                    if clear_comments:
                        cell.comment = None

                    count += 1

            return f"Processed {count} cells in {cell_range}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_copy_range(
    file_path: str,
    source_range: str,
    destination_cell: str,
    copy_values: bool = True,
    copy_styles: bool = True,
    copy_dimensions: bool = False,
    sheet_name: str = "",
) -> str:
    """Copy values and styles within the same worksheet."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            source = _get_cells(ws, source_range)
            destination = ws[destination_cell]

            start_row = destination.row
            start_col = destination.column

            for row_index, row in enumerate(source):
                for col_index, source_cell in enumerate(row):
                    target = ws.cell(
                        row=start_row + row_index,
                        column=start_col + col_index,
                    )

                    if copy_values:
                        target.value = source_cell.value

                    if copy_styles:
                        if source_cell.has_style:
                            target._style = copy(source_cell._style)

                        target.number_format = source_cell.number_format
                        target.alignment = copy(source_cell.alignment)
                        target.protection = copy(source_cell.protection)

                    if source_cell.hyperlink:
                        target._hyperlink = copy(source_cell.hyperlink)

                    if source_cell.comment:
                        target.comment = copy(source_cell.comment)

            if copy_dimensions and source:
                source_start_row = source[0][0].row

                for row_index in range(len(source)):
                    target_row = start_row + row_index
                    source_row = source_start_row + row_index

                    ws.row_dimensions[target_row].height = (
                        ws.row_dimensions[source_row].height
                    )

            return f"Range copied to {destination_cell}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 17. FORMULA AUDIT
# ============================================================

@tool
async def excel_find_formulas(
    file_path: str,
    sheet_name: str = "",
    max_results: int = 500,
) -> str:
    """Find formulas in workbook."""

    def operation():
        if max_results < 1:
            raise ValueError("max_results must be positive.")

        def read(wb):
            sheets = (
                [wb[sheet_name]]
                if sheet_name
                else wb.worksheets
            )

            results = []

            for ws in sheets:
                for row in ws.iter_rows():
                    for cell in row:
                        value = cell.value

                        if (
                            isinstance(value, str)
                            and value.startswith("=")
                        ):
                            results.append({
                                "sheet": ws.title,
                                "cell": cell.coordinate,
                                "formula": value,
                            })

                            if len(results) >= max_results:
                                break

                    if len(results) >= max_results:
                        break

                if len(results) >= max_results:
                    break

            return {
                "formulas_found": len(results),
                "results": results,
                "limit_reached": len(results) >= max_results,
            }

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_get_formula_errors(
    file_path: str,
    sheet_name: str = "",
) -> str:
    """Find cached Excel formula errors."""

    def operation():
        def read(wb):
            sheets = (
                [wb[sheet_name]]
                if sheet_name
                else wb.worksheets
            )

            errors = []

            for ws in sheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if cell.data_type == "e":
                            errors.append({
                                "sheet": ws.title,
                                "cell": cell.coordinate,
                                "error": _cell_value(cell.value),
                            })

            return errors

        return _json_result(
            _read_workbook(
                file_path,
                read,
                data_only=True,
            )
        )

    return await _run(operation)


# ============================================================
# 18. PROTECTION
# ============================================================

@tool
async def excel_protect_sheet(
    file_path: str,
    sheet_name: str,
    password: str,
    enabled: bool = True,
) -> str:
    """Protect or unprotect a worksheet."""

    def operation():
        def edit(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            ws = wb[sheet_name]
            ws.protection.sheet = enabled

            if enabled:
                ws.protection.set_password(password)
            else:
                ws.protection.set_password("")

            return f"Sheet protection enabled={enabled}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_protect_workbook_structure(
    file_path: str,
    password: str,
    enabled: bool = True,
) -> str:
    """Protect or unprotect workbook structure."""

    def operation():
        def edit(wb):
            wb.security.lockStructure = enabled

            if enabled:
                wb.security.set_workbook_password(password)
            else:
                wb.security.workbookPassword = None

            return f"Workbook structure protection enabled={enabled}."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 19. PRINT AND PAGE SETTINGS
# ============================================================

@tool
async def excel_set_print_settings(
    file_path: str,
    print_area: str = "",
    orientation: str = "landscape",
    paper_size: str = "A4",
    fit_width: int = 1,
    fit_height: int = 0,
    sheet_name: str = "",
) -> str:
    """Configure print area and page layout."""

    def operation():
        paper_sizes = {
            "A4": "9",
            "A3": "8",
            "A5": "11",
            "LETTER": "1",
            "LEGAL": "5",
        }

        normalized_paper = paper_size.upper()

        if normalized_paper not in paper_sizes:
            raise ValueError("Unsupported paper size.")

        if orientation not in ("portrait", "landscape"):
            raise ValueError("Invalid orientation.")

        if fit_width < 0 or fit_height < 0:
            raise ValueError("Fit dimensions cannot be negative.")

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            if print_area:
                ws.print_area = print_area

            ws.page_setup.orientation = orientation
            ws.page_setup.paperSize = paper_sizes[normalized_paper]
            ws.page_setup.fitToWidth = fit_width
            ws.page_setup.fitToHeight = fit_height

            ws.sheet_properties.pageSetUpPr.fitToPage = True

            return "Print settings updated."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


@tool
async def excel_set_page_margins(
    file_path: str,
    left: float = 0.25,
    right: float = 0.25,
    top: float = 0.5,
    bottom: float = 0.5,
    header: float = 0.2,
    footer: float = 0.2,
    sheet_name: str = "",
) -> str:
    """Set page margins."""

    def operation():
        values = [left, right, top, bottom, header, footer]

        if any(value < 0 for value in values):
            raise ValueError("Margins cannot be negative.")

        margins = PageMargins(
            left=left,
            right=right,
            top=top,
            bottom=bottom,
            header=header,
            footer=footer,
        )

        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)
            ws.page_margins = margins
            return "Page margins updated."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 20. CHART MANAGEMENT
# ============================================================

@tool
async def excel_list_charts(
    file_path: str,
    sheet_name: str = "",
) -> str:
    """List charts in a worksheet."""

    def operation():
        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)
            results = []

            for index, chart in enumerate(ws._charts):
                results.append({
                    "index": index,
                    "type": type(chart).__name__,
                    "title": str(chart.title),
                    "anchor": str(chart.anchor),
                })

            return results

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_delete_chart(
    file_path: str,
    chart_index: int,
    sheet_name: str = "",
) -> str:
    """Delete a chart by zero-based index."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            if not 0 <= chart_index < len(ws._charts):
                raise ValueError("Chart index not found.")

            del ws._charts[chart_index]

            return f"Chart {chart_index} deleted."

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 21. ADVANCED INSPECTION
# ============================================================

@tool
async def excel_inspect_sheet(
    file_path: str,
    sheet_name: str,
) -> str:
    """Inspect worksheet structure."""

    def operation():
        def read(wb):
            if sheet_name not in wb.sheetnames:
                raise ValueError("Sheet not found.")

            ws = wb[sheet_name]

            hidden_rows = [
                index
                for index, dimension in ws.row_dimensions.items()
                if dimension.hidden
            ]

            hidden_columns = [
                key
                for key, dimension in ws.column_dimensions.items()
                if dimension.hidden
            ]

            freeze_panes = ws.freeze_panes

            return {
                "name": ws.title,
                "dimensions": ws.calculate_dimension(),
                "max_row": ws.max_row,
                "max_column": ws.max_column,
                "sheet_state": ws.sheet_state,
                "merged_ranges": [
                    str(item)
                    for item in ws.merged_cells.ranges
                ],
                "hidden_rows": hidden_rows,
                "hidden_columns": hidden_columns,
                "freeze_panes": (
                    freeze_panes.coordinate
                    if hasattr(freeze_panes, "coordinate")
                    else freeze_panes
                ),
                "tables": list(ws.tables.keys()),
                "charts_count": len(ws._charts),
                "images_count": len(ws._images),
                "conditional_formatting_rules": len(
                    ws.conditional_formatting
                ),
                "data_validation_rules": len(
                    ws.data_validations.dataValidation
                ),
            }

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_inspect_cell(
    file_path: str,
    cell_address: str,
    sheet_name: str = "",
) -> str:
    """Inspect cell properties."""

    def operation():
        def read(wb):
            ws = _get_sheet(wb, sheet_name or None)
            cell = ws[cell_address]

            color = None

            if cell.font.color and cell.font.color.type == "rgb":
                color = str(cell.font.color.rgb)

            return {
                "coordinate": cell.coordinate,
                "value": _cell_value(cell.value),
                "data_type": cell.data_type,
                "number_format": cell.number_format,
                "style_id": cell.style_id,
                "has_style": cell.has_style,
                "font": {
                    "name": cell.font.name,
                    "size": cell.font.sz,
                    "bold": cell.font.bold,
                    "italic": cell.font.italic,
                    "color": color,
                },
                "fill_type": cell.fill.fill_type,
                "alignment": {
                    "horizontal": cell.alignment.horizontal,
                    "vertical": cell.alignment.vertical,
                    "wrap_text": cell.alignment.wrap_text,
                },
                "hyperlink": (
                    cell.hyperlink.target
                    if cell.hyperlink
                    else None
                ),
                "comment": (
                    cell.comment.text
                    if cell.comment
                    else None
                ),
            }

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_list_tables(
    file_path: str,
    sheet_name: str = "",
) -> str:
    """List Excel tables."""

    def operation():
        def read(wb):
            sheets = (
                [wb[sheet_name]]
                if sheet_name
                else wb.worksheets
            )

            results = []

            for ws in sheets:
                for name, table in ws.tables.items():
                    results.append({
                        "sheet": ws.title,
                        "name": name,
                        "range": table.ref,
                    })

            return results

        return _json_result(_read_workbook(file_path, read))

    return await _run(operation)


@tool
async def excel_delete_table(
    file_path: str,
    table_name: str,
    sheet_name: str = "",
) -> str:
    """Delete an Excel table definition."""

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            if table_name not in ws.tables:
                raise ValueError("Table not found.")

            del ws.tables[table_name]

            return f"Table deleted: {table_name}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 22. FULL WORKBOOK INSPECTION
# ============================================================

@tool
async def excel_full_inspection(file_path: str) -> str:
    """Generate a comprehensive workbook inspection report."""

    def operation():
        path = _get_path(file_path)

        def read(wb):
            report = {
                "file": str(path),
                "size_bytes": path.stat().st_size,
                "active_sheet": (
                    wb.active.title
                    if wb.active is not None
                    else None
                ),
                "sheet_count": len(wb.worksheets),
                "sheet_names": wb.sheetnames,
                "named_ranges": {
                    name: item.attr_text
                    for name, item in wb.defined_names.items()
                },
                "sheets": [],
            }

            for ws in wb.worksheets:
                formula_count = 0
                error_count = 0

                for row in ws.iter_rows():
                    for cell in row:
                        value = cell.value

                        if (
                            isinstance(value, str)
                            and value.startswith("=")
                        ):
                            formula_count += 1

                        if cell.data_type == "e":
                            error_count += 1

                report["sheets"].append({
                    "name": ws.title,
                    "state": ws.sheet_state,
                    "dimensions": ws.calculate_dimension(),
                    "rows": ws.max_row,
                    "columns": ws.max_column,
                    "formulas": formula_count,
                    "errors": error_count,
                    "tables": list(ws.tables.keys()),
                    "charts": len(ws._charts),
                    "images": len(ws._images),
                    "merged_cells": [
                        str(item)
                        for item in ws.merged_cells.ranges
                    ],
                })

            return report

        return _json_result(_read_workbook(str(path), read))

    return await _run(operation)


# ============================================================
# 23. SAFE UNMERGE
# ============================================================

@tool
async def excel_safe_unmerge(
    file_path: str,
    cell_range: str,
    sheet_name: str = "",
) -> str:
    """
    Safely unmerge a range if it is currently merged.
    This is a LangChain tool and accepts file_path, not Worksheet.
    """

    def operation():
        def edit(wb):
            ws = _get_sheet(wb, sheet_name or None)

            merged_ranges = {
                str(item)
                for item in ws.merged_cells.ranges
            }

            if cell_range not in merged_ranges:
                return f"Range is not merged: {cell_range}"

            ws.unmerge_cells(cell_range)

            return f"Successfully unmerged: {cell_range}"

        return _edit_workbook(file_path, edit)

    return await _run(operation)


# ============================================================
# 24. TOOL REGISTRY
# ============================================================

EXCELL_TOOLS = [
    # File management
    excel_create_file,
    excel_copy_file,
    excel_delete_file,
    excel_file_info,

    # Sheet management
    excel_list_sheets,
    excel_create_sheet,
    excel_delete_sheet,
    excel_rename_sheet,

    # Read
    excel_read_data,
    excel_read_cell,
    excel_search_value,

    # Write and update
    excel_write_cell,
    excel_write_range,
    excel_append_row,
    excel_insert_rows,
    excel_delete_rows,
    excel_insert_columns,
    excel_delete_columns,
    excel_replace_value,

    # Formatting
    excel_format_cell,
    excel_set_border,
    excel_set_number_format,
    excel_set_column_width,
    excel_set_row_height,

    # Tables
    excel_create_table,
    excel_auto_filter,
    excel_sort_data,

    # Layout
    excel_merge_cells,
    excel_unmerge_cells,
    excel_freeze_panes,
    excel_set_sheet_visibility,

    # Charts
    excel_create_chart,

    # Export and statistics
    excel_save_file,
    excel_export_csv,
    excel_get_statistics,

    # Workbook properties
    excel_get_workbook_properties,
    excel_set_workbook_properties,
    excel_set_active_sheet,
    excel_copy_sheet,
    excel_move_sheet,
    excel_set_sheet_tab_color,
    excel_set_zoom,

    # Rows and columns
    excel_hide_rows,
    excel_hide_columns,
    excel_auto_adjust_columns,
    excel_group_rows,
    excel_group_columns,

    # Conditional formatting
    excel_add_color_scale,
    excel_add_conditional_rule,
    excel_add_formula_conditional_rule,

    # Data validation
    excel_add_dropdown,
    excel_add_numeric_validation,
    excel_remove_data_validations,

    # Hyperlinks and comments
    excel_set_hyperlink,
    excel_add_comment,
    excel_remove_comments,

    # Named ranges
    excel_create_named_range,
    excel_list_named_ranges,
    excel_delete_named_range,

    # Data cleaning
    excel_remove_duplicate_rows,
    excel_remove_empty_rows,
    excel_clear_range,
    excel_copy_range,

    # Formula audit
    excel_find_formulas,
    excel_get_formula_errors,

    # Protection
    excel_protect_sheet,
    excel_protect_workbook_structure,

    # Print settings
    excel_set_print_settings,
    excel_set_page_margins,

    # Chart management
    excel_list_charts,
    excel_delete_chart,

    # Inspection
    excel_inspect_sheet,
    excel_inspect_cell,
    excel_list_tables,
    excel_delete_table,
    excel_full_inspection,

    # Safe operations
    excel_safe_unmerge,
]