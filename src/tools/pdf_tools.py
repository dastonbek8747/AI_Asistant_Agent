
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from io import BytesIO
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

import pdfplumber

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, LETTER, landscape, portrait
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak,
    Table,
    TableStyle,
)

from langchain_core.tools import tool


logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

SUPPORTED_PAGE_SIZES = {
    "A4": A4,
    "LETTER": LETTER,
}

DEFAULT_OUTPUT_DIR = Path("../static/creating_files/pdf")
DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# COMMON HELPERS
# ============================================================

def _get_path(path: str) -> Path:
    return Path(path).expanduser().resolve()


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _check_pdf(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"PDF file not found: {path}")

    if not path.is_file():
        raise ValueError(f"Not a file: {path}")

    if path.suffix.lower() != ".pdf":
        raise ValueError("File must have .pdf extension")


def _get_reader(
    path: Path,
    password: Optional[str] = None,
) -> PdfReader:
    _check_pdf(path)

    reader = PdfReader(str(path), strict=False)

    if reader.is_encrypted:
        if not password:
            raise PermissionError(
                "PDF is encrypted. Password is required."
            )

        result = reader.decrypt(password)

        if result == 0:
            raise PermissionError("Incorrect PDF password")

    return reader


def _get_writer() -> PdfWriter:
    return PdfWriter()


def _save_writer(
    writer: PdfWriter,
    output_path: Path,
) -> str:
    _ensure_parent(output_path)

    with output_path.open("wb") as file:
        writer.write(file)

    return str(output_path)


def _parse_pages(
    pages: str,
    total_pages: int,
) -> list[int]:
    """
    Parse page selection.

    Examples:
        1-3
        1,3,5
        1-3,5,7-9

    Page numbers are 1-based.
    """

    selected = set()

    for part in pages.split(","):
        part = part.strip()

        if not part:
            continue

        if "-" in part:
            start, end = part.split("-", 1)

            start = int(start.strip())
            end = int(end.strip())

            if start > end:
                raise ValueError(
                    f"Invalid page range: {part}"
                )

            for page in range(start, end + 1):
                selected.add(page)

        else:
            selected.add(int(part))

    for page in selected:
        if page < 1 or page > total_pages:
            raise ValueError(
                f"Page {page} does not exist. "
                f"Document has {total_pages} pages."
            )

    return sorted(selected)


def _register_unicode_font() -> str:
    """
    Register DejaVu Sans if available.
    This helps render Uzbek characters.
    """

    font_candidates = [
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "DejaVu",
        ),
        (
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
            "Liberation",
        ),
    ]

    for font_path, font_name in font_candidates:
        if os.path.exists(font_path):
            try:
                if font_name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(
                        TTFont(font_name, font_path)
                    )

                return font_name

            except Exception:
                logger.exception(
                    "Could not register font: %s",
                    font_path,
                )

    return "Helvetica"


def _get_page_size(name: str):
    name = name.upper()

    if name not in SUPPORTED_PAGE_SIZES:
        raise ValueError(
            "Supported page sizes: A4, LETTER"
        )

    return SUPPORTED_PAGE_SIZES[name]


# ============================================================
# 1. PDF FILE MANAGEMENT
# ============================================================

@tool
async def pdf_get_file_info(
    file_path: str,
) -> str:
    """
    Get PDF file size, page count, encryption status and metadata.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        metadata = {}

        if reader.metadata:
            metadata = {
                str(key): str(value)
                for key, value in reader.metadata.items()
                if value is not None
            }

        return {
            "file_path": str(path),
            "file_name": path.name,
            "size_bytes": path.stat().st_size,
            "size_mb": round(
                path.stat().st_size / (1024 * 1024),
                2,
            ),
            "page_count": len(reader.pages),
            "is_encrypted": reader.is_encrypted,
            "metadata": metadata,
        }

    try:
        result = await asyncio.to_thread(run)
        return json.dumps(result, ensure_ascii=False, indent=2)

    except Exception as exc:
        return f"PDF info error: {exc}"


@tool
async def pdf_copy_file(
    source_path: str,
    destination_path: str,
) -> str:
    """
    Copy a PDF file to another location.
    """

    def run():
        source = _get_path(source_path)
        destination = _get_path(destination_path)

        _check_pdf(source)
        _ensure_parent(destination)

        import shutil
        shutil.copy2(source, destination)

        return str(destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF copied successfully: {result}"

    except Exception as exc:
        return f"PDF copy error: {exc}"


@tool
async def pdf_delete_file(
    file_path: str,
) -> str:
    """
    Delete a PDF file. Use only when explicitly requested.
    """

    def run():
        path = _get_path(file_path)
        _check_pdf(path)
        path.unlink()

        return str(path)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF deleted: {result}"

    except Exception as exc:
        return f"PDF delete error: {exc}"


# ============================================================
# 2. PDF READING AND EXTRACTION
# ============================================================

@tool
async def pdf_extract_text(
    file_path: str,
    password: Optional[str] = None,
) -> str:
    """
    Extract all text from a PDF document.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path, password)

        output = []

        for index, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""

            output.append(
                f"\n{'=' * 30}\n"
                f"PAGE {index}\n"
                f"{'=' * 30}\n"
                f"{text}"
            )

        return "\n".join(output)

    try:
        return await asyncio.to_thread(run)

    except Exception as exc:
        return f"PDF text extraction error: {exc}"


@tool
async def pdf_extract_page_text(
    file_path: str,
    page_number: int,
    password: Optional[str] = None,
) -> str:
    """
    Extract text from one PDF page. Page numbering starts at 1.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path, password)

        if page_number < 1 or page_number > len(reader.pages):
            raise ValueError("Invalid page number")

        page = reader.pages[page_number - 1]

        return page.extract_text() or ""

    try:
        return await asyncio.to_thread(run)

    except Exception as exc:
        return f"PDF page extraction error: {exc}"


@tool
async def pdf_search_text(
    file_path: str,
    query: str,
    password: Optional[str] = None,
) -> str:
    """
    Search for a phrase in a PDF and return matching pages.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path, password)

        results = []

        for index, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""

            if query.lower() in text.lower():
                results.append({
                    "page": index,
                    "matched_text": text[:3000],
                })

        return {
            "query": query,
            "matches": results,
            "match_count": len(results),
        }

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF search error: {exc}"


@tool
async def pdf_get_document_statistics(
    file_path: str,
) -> str:
    """
    Get document statistics such as words, characters and pages.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        page_results = []
        total_text = []

        for index, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            total_text.append(text)

            page_results.append({
                "page": index,
                "characters": len(text),
                "words": len(text.split()),
            })

        full_text = "\n".join(total_text)

        return {
            "file": path.name,
            "pages": len(reader.pages),
            "total_characters": len(full_text),
            "total_words": len(full_text.split()),
            "page_statistics": page_results,
        }

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF statistics error: {exc}"


@tool
async def pdf_extract_tables(
    file_path: str,
) -> str:
    """
    Extract tables from PDF pages using pdfplumber.
    """

    def run():
        path = _get_path(file_path)
        _check_pdf(path)

        results = []

        with pdfplumber.open(path) as pdf:
            for page_number, page in enumerate(
                pdf.pages,
                start=1,
            ):
                tables = page.extract_tables() or []

                for table_index, table in enumerate(
                    tables,
                    start=1,
                ):
                    results.append({
                        "page": page_number,
                        "table_number": table_index,
                        "rows": table,
                    })

        return results

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF table extraction error: {exc}"


# ============================================================
# 3. PDF CREATION
# ============================================================

@tool
async def pdf_create_from_text(
    output_path: str,
    title: str,
    text: str,
    page_size: str = "A4",
    font_size: int = 11,
) -> str:
    """
    Create a new PDF document from plain text.

    Supports Uzbek Unicode characters when DejaVu Sans
    is installed on the system.
    """

    def run():
        path = _get_path(output_path)
        _ensure_parent(path)

        selected_page_size = _get_page_size(page_size)
        font_name = _register_unicode_font()

        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            "CustomTitle",
            parent=styles["Title"],
            fontName=font_name,
            fontSize=20,
            leading=26,
            alignment=TA_CENTER,
            spaceAfter=20,
        )

        body_style = ParagraphStyle(
            "CustomBody",
            parent=styles["BodyText"],
            fontName=font_name,
            fontSize=font_size,
            leading=font_size * 1.5,
            alignment=TA_LEFT,
            spaceAfter=8,
            wordWrap="CJK",
        )

        story = []

        if title:
            story.append(
                Paragraph(escape(title), title_style)
            )
            story.append(Spacer(1, 10))

        for paragraph_text in text.split("\n"):
            if not paragraph_text.strip():
                story.append(Spacer(1, 8))
                continue

            safe_text = escape(paragraph_text)

            story.append(
                Paragraph(safe_text, body_style)
            )

        document = SimpleDocTemplate(
            str(path),
            pagesize=selected_page_size,
            rightMargin=20 * mm,
            leftMargin=20 * mm,
            topMargin=20 * mm,
            bottomMargin=20 * mm,
            title=title,
        )

        document.build(story)

        return str(path)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF created successfully: {result}"

    except Exception as exc:
        return f"PDF creation error: {exc}"


@tool
async def pdf_create_from_table(
    output_path: str,
    title: str,
    headers_json: str,
    rows_json: str,
) -> str:
    """
    Create a PDF document containing a table.

    headers_json example:
    ["Name", "Age", "City"]

    rows_json example:
    [["Ali", "25", "Tashkent"], ["Vali", "30", "Urgench"]]
    """

    def run():
        path = _get_path(output_path)
        _ensure_parent(path)

        headers = json.loads(headers_json)
        rows = json.loads(rows_json)

        if not isinstance(headers, list):
            raise ValueError("Headers must be a JSON list")

        if not isinstance(rows, list):
            raise ValueError("Rows must be a JSON list")

        font_name = _register_unicode_font()
        styles = getSampleStyleSheet()

        story = []

        title_style = ParagraphStyle(
            "TableTitle",
            parent=styles["Title"],
            fontName=font_name,
            fontSize=18,
            alignment=TA_CENTER,
            spaceAfter=20,
        )

        if title:
            story.append(
                Paragraph(escape(title), title_style)
            )

        table_data = [
            [str(item) for item in headers]
        ]

        for row in rows:
            table_data.append(
                [str(item) for item in row]
            )

        table = Table(
            table_data,
            repeatRows=1,
        )

        table.setStyle(
            TableStyle([
                (
                    "BACKGROUND",
                    (0, 0),
                    (-1, 0),
                    colors.HexColor("#243B53"),
                ),
                (
                    "TEXTCOLOR",
                    (0, 0),
                    (-1, 0),
                    colors.white,
                ),
                (
                    "FONTNAME",
                    (0, 0),
                    (-1, -1),
                    font_name,
                ),
                (
                    "GRID",
                    (0, 0),
                    (-1, -1),
                    0.5,
                    colors.grey,
                ),
                (
                    "VALIGN",
                    (0, 0),
                    (-1, -1),
                    "MIDDLE",
                ),
                (
                    "PADDING",
                    (0, 0),
                    (-1, -1),
                    7,
                ),
            ])
        )

        story.append(table)

        document = SimpleDocTemplate(
            str(path),
            pagesize=A4,
            rightMargin=15 * mm,
            leftMargin=15 * mm,
            topMargin=20 * mm,
            bottomMargin=20 * mm,
            title=title,
        )

        document.build(story)

        return str(path)

    try:
        result = await asyncio.to_thread(run)
        return f"Table PDF created: {result}"

    except Exception as exc:
        return f"Table PDF creation error: {exc}"


# ============================================================
# 4. PDF MERGE AND SPLIT
# ============================================================

@tool
async def pdf_merge_files(
    input_paths_json: str,
    output_path: str,
) -> str:
    """
    Merge multiple PDF files into one PDF.

    input_paths_json example:
    ["file1.pdf", "file2.pdf"]
    """

    def run():
        input_paths = json.loads(input_paths_json)

        if not isinstance(input_paths, list) or not input_paths:
            raise ValueError("At least one PDF is required")

        writer = _get_writer()

        for file_path in input_paths:
            path = _get_path(file_path)
            reader = _get_reader(path)

            for page in reader.pages:
                writer.add_page(page)

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF files merged: {result}"

    except Exception as exc:
        return f"PDF merge error: {exc}"


@tool
async def pdf_extract_pages(
    file_path: str,
    pages: str,
    output_path: str,
) -> str:
    """
    Extract selected pages into a new PDF.

    Example pages:
    1-3
    1,3,5
    1-3,7,9-11
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        selected_pages = _parse_pages(
            pages,
            len(reader.pages),
        )

        writer = _get_writer()

        for page_number in selected_pages:
            writer.add_page(
                reader.pages[page_number - 1]
            )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"Selected PDF pages extracted: {result}"

    except Exception as exc:
        return f"PDF page extraction error: {exc}"


@tool
async def pdf_split_into_pages(
    file_path: str,
    output_directory: str,
) -> str:
    """
    Split a PDF into individual one-page PDF files.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        output_dir = _get_path(output_directory)
        output_dir.mkdir(parents=True, exist_ok=True)

        created_files = []

        for index, page in enumerate(
            reader.pages,
            start=1,
        ):
            writer = _get_writer()
            writer.add_page(page)

            output_file = (
                output_dir /
                f"{path.stem}_page_{index}.pdf"
            )

            _save_writer(writer, output_file)
            created_files.append(str(output_file))

        return created_files

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            {
                "created_count": len(result),
                "files": result,
            },
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF split error: {exc}"


# ============================================================
# 5. PDF PAGE MANAGEMENT
# ============================================================

@tool
async def pdf_rotate_pages(
    file_path: str,
    pages: str,
    rotation: int,
    output_path: str,
) -> str:
    """
    Rotate selected pages by 90, 180 or 270 degrees.
    """

    def run():
        if rotation not in (90, 180, 270):
            raise ValueError(
                "Rotation must be 90, 180 or 270"
            )

        path = _get_path(file_path)
        reader = _get_reader(path)

        selected_pages = set(
            _parse_pages(pages, len(reader.pages))
        )

        writer = _get_writer()

        for index, page in enumerate(
            reader.pages,
            start=1,
        ):
            if index in selected_pages:
                page.rotate(rotation)

            writer.add_page(page)

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF pages rotated: {result}"

    except Exception as exc:
        return f"PDF rotation error: {exc}"


@tool
async def pdf_delete_pages(
    file_path: str,
    pages: str,
    output_path: str,
) -> str:
    """
    Delete selected pages from a PDF.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        selected = set(
            _parse_pages(pages, len(reader.pages))
        )

        if len(selected) == len(reader.pages):
            raise ValueError(
                "Cannot delete every page from the PDF"
            )

        writer = _get_writer()

        for index, page in enumerate(
            reader.pages,
            start=1,
        ):
            if index not in selected:
                writer.add_page(page)

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF pages deleted: {result}"

    except Exception as exc:
        return f"PDF delete pages error: {exc}"


@tool
async def pdf_reorder_pages(
    file_path: str,
    page_order_json: str,
    output_path: str,
) -> str:
    """
    Reorder PDF pages.

    Example:
    [3, 1, 2, 4]

    Page numbers are 1-based.
    Every page must be included exactly once.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        order = json.loads(page_order_json)

        expected = set(range(1, len(reader.pages) + 1))

        if (
            not isinstance(order, list)
            or len(order) != len(reader.pages)
            or set(order) != expected
        ):
            raise ValueError(
                "Order must contain every page exactly once"
            )

        writer = _get_writer()

        for page_number in order:
            writer.add_page(
                reader.pages[page_number - 1]
            )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF pages reordered: {result}"

    except Exception as exc:
        return f"PDF reorder error: {exc}"


# ============================================================
# 6. PDF METADATA
# ============================================================

@tool
async def pdf_update_metadata(
    file_path: str,
    output_path: str,
    title: str = "",
    author: str = "",
    subject: str = "",
    keywords: str = "",
    creator: str = "",
) -> str:
    """
    Update PDF metadata fields.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        writer = _get_writer()
        writer.clone_document_from_reader(reader)

        metadata = {
            "/Title": title,
            "/Author": author,
            "/Subject": subject,
            "/Keywords": keywords,
            "/Creator": creator,
        }

        writer.add_metadata({
            key: value
            for key, value in metadata.items()
            if value
        })

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF metadata updated: {result}"

    except Exception as exc:
        return f"PDF metadata error: {exc}"


# ============================================================
# 7. PDF SECURITY
# ============================================================

@tool
async def pdf_encrypt(
    file_path: str,
    output_path: str,
    password: str,
) -> str:
    """
    Encrypt a PDF with a user-provided password.
    """

    def run():
        if not password:
            raise ValueError("Password cannot be empty")

        path = _get_path(file_path)
        reader = _get_reader(path)

        writer = _get_writer()
        writer.clone_document_from_reader(reader)

        writer.encrypt(
            user_password=password,
            owner_password=password,
            algorithm="AES-256",
        )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF encrypted: {result}"

    except Exception as exc:
        return f"PDF encryption error: {exc}"


@tool
async def pdf_decrypt(
    file_path: str,
    output_path: str,
    password: str,
) -> str:
    """
    Decrypt a PDF using its valid password.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path, password)

        writer = _get_writer()
        writer.clone_document_from_reader(reader)

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"PDF decrypted: {result}"

    except Exception as exc:
        return f"PDF decryption error: {exc}"


# ============================================================
# 8. PDF TEXT OVERLAY
# ============================================================

def _create_text_overlay(
    text: str,
    page_width: float,
    page_height: float,
    x: float,
    y: float,
    font_size: int,
) -> BytesIO:
    """
    Create a one-page PDF overlay in memory.
    Coordinates are PDF points, starting from bottom-left.
    """

    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    canvas_obj = canvas.Canvas(
        buffer,
        pagesize=(page_width, page_height),
    )

    font_name = _register_unicode_font()

    canvas_obj.setFont(font_name, font_size)
    canvas_obj.drawString(x, y, text)

    canvas_obj.save()
    buffer.seek(0)

    return buffer


@tool
async def pdf_add_text_to_page(
    file_path: str,
    output_path: str,
    page_number: int,
    text: str,
    x: float = 50,
    y: float = 50,
    font_size: int = 12,
) -> str:
    """
    Add text on top of an existing PDF page.

    Coordinates use PDF points from bottom-left.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        if page_number < 1 or page_number > len(reader.pages):
            raise ValueError("Invalid page number")

        writer = _get_writer()

        for page in reader.pages:
            writer.add_page(page)

        target_page = writer.pages[page_number - 1]

        width = float(target_page.mediabox.width)
        height = float(target_page.mediabox.height)

        overlay_buffer = _create_text_overlay(
            text,
            width,
            height,
            x,
            y,
            font_size,
        )

        overlay_reader = PdfReader(overlay_buffer)

        target_page.merge_page(
            overlay_reader.pages[0]
        )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"Text added to PDF: {result}"

    except Exception as exc:
        return f"PDF text overlay error: {exc}"


@tool
async def pdf_add_page_numbers(
    file_path: str,
    output_path: str,
    start_number: int = 1,
    font_size: int = 10,
) -> str:
    """
    Add page numbers at the bottom center of every page.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        writer = _get_writer()

        for index, page in enumerate(
            reader.pages,
            start=0,
        ):
            writer.add_page(page)

            target_page = writer.pages[index]

            width = float(target_page.mediabox.width)
            height = float(target_page.mediabox.height)

            page_number = start_number + index

            from reportlab.pdfgen import canvas

            buffer = BytesIO()

            canvas_obj = canvas.Canvas(
                buffer,
                pagesize=(width, height),
            )

            font_name = _register_unicode_font()

            canvas_obj.setFont(font_name, font_size)

            canvas_obj.drawCentredString(
                width / 2,
                20,
                str(page_number),
            )

            canvas_obj.save()
            buffer.seek(0)

            overlay = PdfReader(buffer)

            target_page.merge_page(
                overlay.pages[0]
            )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"Page numbers added: {result}"

    except Exception as exc:
        return f"PDF page numbering error: {exc}"


@tool
async def pdf_add_watermark(
    file_path: str,
    output_path: str,
    watermark_text: str,
    font_size: int = 40,
) -> str:
    """
    Add a diagonal text watermark to every PDF page.
    """

    def run():
        from reportlab.pdfgen import canvas

        path = _get_path(file_path)
        reader = _get_reader(path)

        writer = _get_writer()

        font_name = _register_unicode_font()

        for page in reader.pages:
            writer.add_page(page)

            target_page = writer.pages[-1]

            width = float(target_page.mediabox.width)
            height = float(target_page.mediabox.height)

            buffer = BytesIO()

            canvas_obj = canvas.Canvas(
                buffer,
                pagesize=(width, height),
            )

            canvas_obj.saveState()
            canvas_obj.translate(width / 2, height / 2)
            canvas_obj.rotate(45)

            canvas_obj.setFillColor(
                colors.Color(
                    0.5,
                    0.5,
                    0.5,
                    alpha=0.25,
                )
            )

            canvas_obj.setFont(
                font_name,
                font_size,
            )

            canvas_obj.drawCentredString(
                0,
                0,
                watermark_text,
            )

            canvas_obj.restoreState()
            canvas_obj.save()

            buffer.seek(0)

            overlay = PdfReader(buffer)

            target_page.merge_page(
                overlay.pages[0]
            )

        destination = _get_path(output_path)

        return _save_writer(writer, destination)

    try:
        result = await asyncio.to_thread(run)
        return f"Watermark added: {result}"

    except Exception as exc:
        return f"PDF watermark error: {exc}"


# ============================================================
# 9. PDF COMPRESSION
# ============================================================

@tool
async def pdf_compress(
    file_path: str,
    output_path: str,
) -> str:
    """
    Compress PDF content streams.

    This does not guarantee a smaller file in every case.
    """

    def run():
        path = _get_path(file_path)
        reader = _get_reader(path)

        writer = _get_writer()

        for page in reader.pages:
            page.compress_content_streams()
            writer.add_page(page)

        destination = _get_path(output_path)

        result = _save_writer(writer, destination)

        return {
            "output": result,
            "original_size": path.stat().st_size,
            "compressed_size": destination.stat().st_size,
        }

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF compression error: {exc}"


# ============================================================
# 10. PDF VALIDATION
# ============================================================

@tool
async def pdf_validate(
    file_path: str,
) -> str:
    """
    Check whether a PDF can be opened and read.
    """

    def run():
        path = _get_path(file_path)
        _check_pdf(path)

        reader = PdfReader(str(path), strict=False)

        if reader.is_encrypted:
            return {
                "valid": False,
                "encrypted": True,
                "message": "PDF is encrypted; password is required",
            }

        page_count = len(reader.pages)

        readable_pages = 0
        empty_pages = []

        for index, page in enumerate(
            reader.pages,
            start=1,
        ):
            try:
                text = page.extract_text() or ""

                readable_pages += 1

                if not text.strip():
                    empty_pages.append(index)

            except Exception:
                empty_pages.append(index)

        return {
            "valid": True,
            "encrypted": False,
            "page_count": page_count,
            "readable_pages": readable_pages,
            "empty_or_unreadable_text_pages": empty_pages,
            "message": (
                "PDF structure opened successfully. "
                "Empty text pages may contain scanned images."
            ),
        }

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF validation error: {exc}"


# ============================================================
# 11. PDF TO IMAGE
# ============================================================

@tool
async def pdf_convert_to_images(
    file_path: str,
    output_directory: str,
    image_format: str = "png",
    dpi: int = 150,
) -> str:
    """
    Convert PDF pages into PNG or JPEG images.

    Requires:
        uv add pdf2image
        sudo apt install poppler-utils
    """

    def run():
        try:
            from pdf2image import convert_from_path
        except ImportError:
            raise ImportError(
                "Install pdf2image: uv add pdf2image"
            )

        path = _get_path(file_path)
        _check_pdf(path)

        output_dir = _get_path(output_directory)
        output_dir.mkdir(parents=True, exist_ok=True)

        image_format_normalized = image_format.lower()

        if image_format_normalized not in ("png", "jpg", "jpeg"):
            raise ValueError(
                "Supported formats: png, jpg, jpeg"
            )

        images = convert_from_path(
            str(path),
            dpi=dpi,
            fmt=image_format_normalized,
        )

        output_files = []

        for index, image in enumerate(
            images,
            start=1,
        ):
            extension = (
                "jpg"
                if image_format_normalized == "jpeg"
                else image_format_normalized
            )

            output_file = (
                output_dir /
                f"{path.stem}_page_{index}.{extension}"
            )

            image.save(
                output_file,
                format=(
                    "JPEG"
                    if extension == "jpg"
                    else "PNG"
                ),
            )

            output_files.append(str(output_file))

        return output_files

    try:
        result = await asyncio.to_thread(run)

        return json.dumps(
            {
                "converted_pages": len(result),
                "files": result,
            },
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return f"PDF to image error: {exc}"


# ============================================================
# 12. PDF TOOLS REGISTRY
# ============================================================

PDF_TOOLS = [
    # File management
    pdf_get_file_info,
    pdf_copy_file,
    pdf_delete_file,

    # Reading and extraction
    pdf_extract_text,
    pdf_extract_page_text,
    pdf_search_text,
    pdf_get_document_statistics,
    pdf_extract_tables,

    # Creation
    pdf_create_from_text,
    pdf_create_from_table,

    # Merge and split
    pdf_merge_files,
    pdf_extract_pages,
    pdf_split_into_pages,

    # Page management
    pdf_rotate_pages,
    pdf_delete_pages,
    pdf_reorder_pages,

    # Metadata
    pdf_update_metadata,

    # Security
    pdf_encrypt,
    pdf_decrypt,

    # Editing
    pdf_add_text_to_page,
    pdf_add_page_numbers,
    pdf_add_watermark,

    # Compression and validation
    pdf_compress,
    pdf_validate,

    # Conversion
    pdf_convert_to_images,
]
