
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

from pathlib import Path
from typing import Optional, Any

from docx import Document
from docx.shared import Inches, Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.table import Table

from langchain_core.tools import tool


# ============================================================
# CONFIGURATION
# ============================================================

WORD_OUTPUT_DIR = Path("../static/creating_files/word")
WORD_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# CORE HELPERS
# ============================================================

def _resolve_path(file_path: str) -> Path:
    """Resolve a Word file path."""
    path = Path(file_path).expanduser()

    if not path.is_absolute():
        path = WORD_OUTPUT_DIR / path

    if path.suffix.lower() != ".docx":
        path = path.with_suffix(".docx")

    return path


def _load_document(file_path: str):
    path = _resolve_path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"Word file not found: {path}")

    return Document(path)


def _save_document(document, file_path: str):
    path = _resolve_path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    return str(path.resolve())


def _get_paragraph(document, index: int):
    if index < 0 or index >= len(document.paragraphs):
        raise IndexError(f"Paragraph index {index} does not exist")

    return document.paragraphs[index]


def _get_table(document, table_index: int):
    if table_index < 0 or table_index >= len(document.tables):
        raise IndexError(f"Table index {table_index} does not exist")

    return document.tables[table_index]


def _rgb(color: str):
    color = color.replace("#", "").strip()

    if len(color) != 6:
        raise ValueError("Color must be HEX format, e.g. FF0000")

    return RGBColor(
        int(color[0:2], 16),
        int(color[2:4], 16),
        int(color[4:6], 16),
    )


def _delete_paragraph(paragraph):
    element = paragraph._element
    element.getparent().remove(element)


def _set_cell_shading(cell, color: str):
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color.replace("#", ""))
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_border(cell, color="000000", size="6"):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()

    borders = tc_pr.first_child_found_in("w:tcBorders")

    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tc_pr.append(borders)

    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = f"w:{edge}"
        element = borders.find(qn(tag))

        if element is None:
            element = OxmlElement(tag)
            borders.append(element)

        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:color"), color.replace("#", ""))


def _add_field(paragraph, field_code: str):
    run = paragraph.add_run()

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")

    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = field_code

    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")

    text = OxmlElement("w:t")
    text.text = "1"

    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")

    run._r.append(begin)
    run._r.append(instruction)
    run._r.append(separate)
    run._r.append(text)
    run._r.append(end)


def _add_hyperlink(paragraph, text: str, url: str):
    relationship_id = paragraph.part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )

    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)

    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")

    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    properties.append(color)

    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(underline)

    run.append(properties)

    text_element = OxmlElement("w:t")
    text_element.text = text
    run.append(text_element)

    hyperlink.append(run)
    paragraph._p.append(hyperlink)


async def _run(function, *args, **kwargs):
    """Run blocking python-docx operations outside the event loop."""
    return await asyncio.to_thread(function, *args, **kwargs)


# ============================================================
# FILE MANAGEMENT
# ============================================================

@tool
async def word_create_file(
    file_path: str,
    title: str = "",
) -> str:
    """Create a new empty DOCX Word document, optionally with a title."""
    def operation():
        path = _resolve_path(file_path)

        if path.exists():
            raise FileExistsError(f"File already exists: {path}")

        path.parent.mkdir(parents=True, exist_ok=True)

        document = Document()

        if title:
            document.add_heading(title, level=0)

        document.save(path)
        return f"Word document created: {path.resolve()}"

    return await _run(operation)


@tool
async def word_copy_file(
    source_path: str,
    destination_path: str,
) -> str:
    """Copy an existing DOCX document to another path."""
    def operation():
        source = _resolve_path(source_path)
        destination = _resolve_path(destination_path)

        if not source.exists():
            raise FileNotFoundError(source)

        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

        return f"Document copied to: {destination.resolve()}"

    return await _run(operation)


@tool
async def word_delete_file(file_path: str) -> str:
    """Delete a DOCX document. This action cannot be undone."""
    def operation():
        path = _resolve_path(file_path)

        if not path.exists():
            raise FileNotFoundError(path)

        path.unlink()
        return f"Deleted: {path}"

    return await _run(operation)


@tool
async def word_file_info(file_path: str) -> str:
    """Get Word document file information including size and modification time."""
    def operation():
        path = _resolve_path(file_path)

        if not path.exists():
            raise FileNotFoundError(path)

        stat = path.stat()

        return json.dumps({
            "file": str(path.resolve()),
            "name": path.name,
            "size_bytes": stat.st_size,
            "size_kb": round(stat.st_size / 1024, 2),
            "modified": stat.st_mtime,
        }, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_save_file(file_path: str) -> str:
    """Open and save an existing Word document."""
    def operation():
        document = _load_document(file_path)
        path = _save_document(document, file_path)
        return f"Document saved: {path}"

    return await _run(operation)


@tool
async def word_export_pdf(file_path: str) -> str:
    """Export a DOCX document to PDF using installed LibreOffice."""
    def operation():
        source = _resolve_path(file_path)

        if not source.exists():
            raise FileNotFoundError(source)

        output_dir = source.parent

        result = subprocess.run(
            [
                "libreoffice",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(output_dir),
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )

        pdf_path = source.with_suffix(".pdf")

        if result.returncode != 0 or not pdf_path.exists():
            raise RuntimeError(
                result.stderr or result.stdout or "PDF conversion failed"
            )

        return f"PDF exported: {pdf_path.resolve()}"

    return await _run(operation)


# ============================================================
# DOCUMENT READING AND INSPECTION
# ============================================================

@tool
async def word_read_document(file_path: str) -> str:
    """Read all paragraphs and tables from a DOCX document."""
    def operation():
        document = _load_document(file_path)
        output = []

        for index, paragraph in enumerate(document.paragraphs):
            if paragraph.text.strip():
                output.append(
                    f"PARAGRAPH {index} [{paragraph.style.name}]: "
                    f"{paragraph.text}"
                )

        for table_index, table in enumerate(document.tables):
            output.append(f"\nTABLE {table_index}:")

            for row in table.rows:
                output.append(
                    " | ".join(cell.text for cell in row.cells)
                )

        return "\n".join(output) or "Document is empty."

    return await _run(operation)


@tool
async def word_get_document_structure(file_path: str) -> str:
    """Get the structural outline of a Word document."""
    def operation():
        document = _load_document(file_path)
        result = []

        for index, paragraph in enumerate(document.paragraphs):
            if paragraph.text.strip():
                result.append({
                    "index": index,
                    "text": paragraph.text,
                    "style": paragraph.style.name,
                })

        tables = []

        for index, table in enumerate(document.tables):
            tables.append({
                "index": index,
                "rows": len(table.rows),
                "columns": len(table.columns),
            })

        return json.dumps({
            "paragraphs": result,
            "tables": tables,
            "sections": len(document.sections),
        }, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_get_document_statistics(file_path: str) -> str:
    """Calculate word count, character count, paragraphs and tables."""
    def operation():
        document = _load_document(file_path)

        paragraph_text = [
            p.text for p in document.paragraphs
        ]

        table_text = [
            cell.text
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        ]

        full_text = " ".join(paragraph_text + table_text)

        return json.dumps({
            "paragraph_count": len(document.paragraphs),
            "table_count": len(document.tables),
            "section_count": len(document.sections),
            "word_count": len(full_text.split()),
            "character_count": len(full_text),
            "image_count": len(document.inline_shapes),
        }, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_inspect_document(file_path: str) -> str:
    """Inspect a Word document and report its contents and formatting structure."""
    def operation():
        document = _load_document(file_path)

        paragraphs = []

        for index, paragraph in enumerate(document.paragraphs):
            paragraphs.append({
                "index": index,
                "text": paragraph.text,
                "style": paragraph.style.name,
                "alignment": str(paragraph.alignment),
                "runs": len(paragraph.runs),
            })

        sections = []

        for section in document.sections:
            sections.append({
                "page_width_inches": round(
                    section.page_width.inches, 2
                ),
                "page_height_inches": round(
                    section.page_height.inches, 2
                ),
                "top_margin_inches": round(
                    section.top_margin.inches, 2
                ),
                "bottom_margin_inches": round(
                    section.bottom_margin.inches, 2
                ),
                "left_margin_inches": round(
                    section.left_margin.inches, 2
                ),
                "right_margin_inches": round(
                    section.right_margin.inches, 2
                ),
            })

        return json.dumps({
            "paragraphs": paragraphs,
            "tables": len(document.tables),
            "images": len(document.inline_shapes),
            "sections": sections,
        }, ensure_ascii=False, indent=2)

    return await _run(operation)


# ============================================================
# PARAGRAPH MANAGEMENT
# ============================================================

@tool
async def word_add_paragraph(
    file_path: str,
    text: str,
    style: str = "Normal",
) -> str:
    """Add a new paragraph to the end of a Word document."""
    def operation():
        document = _load_document(file_path)
        document.add_paragraph(text, style=style)
        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_insert_paragraph(
    file_path: str,
    paragraph_index: int,
    text: str,
) -> str:
    """Insert a paragraph before the specified paragraph index."""
    def operation():
        document = _load_document(file_path)

        if paragraph_index < 0 or paragraph_index > len(document.paragraphs):
            raise IndexError("Invalid paragraph index")

        if paragraph_index == len(document.paragraphs):
            document.add_paragraph(text)
        else:
            target = document.paragraphs[paragraph_index]
            new_element = OxmlElement("w:p")
            target._p.addprevious(new_element)

            new_paragraph = Paragraph(
                new_element,
                target._parent,
            )
            new_paragraph.add_run(text)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_edit_paragraph(
    file_path: str,
    paragraph_index: int,
    new_text: str,
) -> str:
    """Replace all text inside a paragraph while preserving its paragraph style."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        paragraph.clear()
        paragraph.add_run(new_text)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_delete_paragraph(
    file_path: str,
    paragraph_index: int,
) -> str:
    """Delete a paragraph using its zero-based index."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        _delete_paragraph(paragraph)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_get_paragraphs(file_path: str) -> str:
    """Return every paragraph with its index and style."""
    def operation():
        document = _load_document(file_path)

        result = [
            {
                "index": index,
                "text": paragraph.text,
                "style": paragraph.style.name,
            }
            for index, paragraph in enumerate(document.paragraphs)
        ]

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_find_text(
    file_path: str,
    search_text: str,
) -> str:
    """Search for text in document paragraphs and tables."""
    def operation():
        document = _load_document(file_path)
        matches = []

        for index, paragraph in enumerate(document.paragraphs):
            if search_text.lower() in paragraph.text.lower():
                matches.append({
                    "type": "paragraph",
                    "index": index,
                    "text": paragraph.text,
                })

        for table_index, table in enumerate(document.tables):
            for row_index, row in enumerate(table.rows):
                for column_index, cell in enumerate(row.cells):
                    if search_text.lower() in cell.text.lower():
                        matches.append({
                            "type": "table_cell",
                            "table": table_index,
                            "row": row_index,
                            "column": column_index,
                            "text": cell.text,
                        })

        return json.dumps(matches, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_replace_text(
    file_path: str,
    search_text: str,
    replacement_text: str,
) -> str:
    """Replace matching text in document paragraphs and table cells."""
    def operation():
        document = _load_document(file_path)
        replacements = 0

        for paragraph in document.paragraphs:
            if search_text in paragraph.text:
                old_text = paragraph.text
                paragraph.clear()
                paragraph.add_run(old_text.replace(
                    search_text,
                    replacement_text,
                ))
                replacements += old_text.count(search_text)

        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    if search_text in cell.text:
                        old_text = cell.text
                        cell.text = old_text.replace(
                            search_text,
                            replacement_text,
                        )
                        replacements += old_text.count(search_text)

        path = _save_document(document, file_path)

        return json.dumps({
            "replacements": replacements,
            "file": path,
        }, ensure_ascii=False)

    return await _run(operation)


# ============================================================
# HEADING MANAGEMENT
# ============================================================

@tool
async def word_add_heading(
    file_path: str,
    text: str,
    level: int = 1,
) -> str:
    """Add a heading. Level must be between 0 and 9."""
    def operation():
        if level < 0 or level > 9:
            raise ValueError("Heading level must be 0-9")

        document = _load_document(file_path)
        document.add_heading(text, level=level)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_update_heading(
    file_path: str,
    paragraph_index: int,
    new_text: str,
) -> str:
    """Update the text of an existing heading paragraph."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        if not paragraph.style.name.lower().startswith("heading"):
            raise ValueError("Selected paragraph is not a heading")

        paragraph.clear()
        paragraph.add_run(new_text)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_get_headings(file_path: str) -> str:
    """Extract all headings from a Word document."""
    def operation():
        document = _load_document(file_path)
        headings = []

        for index, paragraph in enumerate(document.paragraphs):
            if paragraph.style.name.lower().startswith("heading"):
                headings.append({
                    "index": index,
                    "level": paragraph.style.name,
                    "text": paragraph.text,
                })

        return json.dumps(headings, ensure_ascii=False, indent=2)

    return await _run(operation)


# ============================================================
# TEXT FORMATTING
# ============================================================

@tool
async def word_format_text(
    file_path: str,
    paragraph_index: int,
    bold: Optional[bool] = None,
    italic: Optional[bool] = None,
    underline: Optional[bool] = None,
    font_size: Optional[float] = None,
    font_name: Optional[str] = None,
    color: Optional[str] = None,
) -> str:
    """Format all runs in a paragraph: bold, italic, underline, font and color."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        for run in paragraph.runs:
            if bold is not None:
                run.bold = bold

            if italic is not None:
                run.italic = italic

            if underline is not None:
                run.underline = underline

            if font_size is not None:
                run.font.size = Pt(font_size)

            if font_name:
                run.font.name = font_name

            if color:
                run.font.color.rgb = _rgb(color)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_format_paragraph(
    file_path: str,
    paragraph_index: int,
    alignment: str = "left",
    keep_together: Optional[bool] = None,
    keep_with_next: Optional[bool] = None,
) -> str:
    """Set paragraph alignment and pagination options."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        alignments = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }

        if alignment.lower() not in alignments:
            raise ValueError("Alignment must be left, center, right or justify")

        paragraph.alignment = alignments[alignment.lower()]

        if keep_together is not None:
            paragraph.paragraph_format.keep_together = keep_together

        if keep_with_next is not None:
            paragraph.paragraph_format.keep_with_next = keep_with_next

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_paragraph_alignment(
    file_path: str,
    paragraph_index: int,
    alignment: str,
) -> str:
    """Set paragraph alignment to left, center, right or justify."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        values = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }

        if alignment.lower() not in values:
            raise ValueError("Invalid alignment")

        paragraph.alignment = values[alignment.lower()]

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_paragraph_spacing(
    file_path: str,
    paragraph_index: int,
    space_before: float = 0,
    space_after: float = 0,
) -> str:
    """Set paragraph spacing before and after in points."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        paragraph.paragraph_format.space_before = Pt(space_before)
        paragraph.paragraph_format.space_after = Pt(space_after)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_line_spacing(
    file_path: str,
    paragraph_index: int,
    spacing: float = 1.0,
) -> str:
    """Set paragraph line spacing, for example 1.0, 1.5 or 2.0."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        if spacing <= 0:
            raise ValueError("Spacing must be greater than zero")

        paragraph.paragraph_format.line_spacing = spacing

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_indent(
    file_path: str,
    paragraph_index: int,
    left_indent: float = 0,
    right_indent: float = 0,
    first_line_indent: float = 0,
) -> str:
    """Set paragraph indents in centimeters."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        fmt = paragraph.paragraph_format
        fmt.left_indent = Cm(left_indent)
        fmt.right_indent = Cm(right_indent)
        fmt.first_line_indent = Cm(first_line_indent)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_font(
    file_path: str,
    font_name: str = "Arial",
    font_size: float = 12,
    color: str = "000000",
) -> str:
    """Set the default font for the document's Normal style."""
    def operation():
        document = _load_document(file_path)
        style = document.styles["Normal"]

        style.font.name = font_name
        style.font.size = Pt(font_size)
        style.font.color.rgb = _rgb(color)

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# LIST MANAGEMENT
# ============================================================

@tool
async def word_add_bullet_list(
    file_path: str,
    items: list[str],
) -> str:
    """Add a bullet list to the document."""
    def operation():
        document = _load_document(file_path)

        for item in items:
            document.add_paragraph(item, style="List Bullet")

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_numbered_list(
    file_path: str,
    items: list[str],
) -> str:
    """Add a numbered list to the document."""
    def operation():
        document = _load_document(file_path)

        for item in items:
            document.add_paragraph(item, style="List Number")

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_list_item(
    file_path: str,
    text: str,
    list_type: str = "bullet",
) -> str:
    """Add one bullet or numbered list item."""
    def operation():
        document = _load_document(file_path)

        styles = {
            "bullet": "List Bullet",
            "number": "List Number",
        }

        if list_type.lower() not in styles:
            raise ValueError("list_type must be bullet or number")

        document.add_paragraph(
            text,
            style=styles[list_type.lower()],
        )

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# TABLE MANAGEMENT
# ============================================================

@tool
async def word_create_table(
    file_path: str,
    rows: int,
    columns: int,
    data: Optional[list[list[str]]] = None,
    style: str = "Table Grid",
) -> str:
    """Create a table and optionally fill it with two-dimensional data."""
    def operation():
        if rows < 1 or columns < 1:
            raise ValueError("Rows and columns must be positive")

        document = _load_document(file_path)
        table = document.add_table(rows=rows, cols=columns)

        try:
            table.style = style
        except KeyError:
            pass

        if data:
            for row_index, row_data in enumerate(data[:rows]):
                for column_index, value in enumerate(row_data[:columns]):
                    table.cell(row_index, column_index).text = str(value)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_read_table(
    file_path: str,
    table_index: int,
) -> str:
    """Read all rows and cells from a table."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        result = [
            [cell.text for cell in row.cells]
            for row in table.rows
        ]

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run(operation)


@tool
async def word_update_table_cell(
    file_path: str,
    table_index: int,
    row_index: int,
    column_index: int,
    text: str,
) -> str:
    """Update the text of a specific table cell."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        table.cell(row_index, column_index).text = text

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_table_row(
    file_path: str,
    table_index: int,
    values: Optional[list[str]] = None,
) -> str:
    """Append a new row to a table."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)
        row = table.add_row()

        if values:
            for index, value in enumerate(values[:len(row.cells)]):
                row.cells[index].text = str(value)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_table_column(
    file_path: str,
    table_index: int,
    width_inches: float = 1.0,
) -> str:
    """Add a new column to a table."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        table.add_column(Inches(width_inches))

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_delete_table_row(
    file_path: str,
    table_index: int,
    row_index: int,
) -> str:
    """Delete a row from a table by index."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        if row_index < 0 or row_index >= len(table.rows):
            raise IndexError("Invalid row index")

        row = table.rows[row_index]
        row._tr.getparent().remove(row._tr)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_delete_table(
    file_path: str,
    table_index: int,
) -> str:
    """Delete an entire table from the document."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        table._element.getparent().remove(table._element)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_format_table(
    file_path: str,
    table_index: int,
    header_background: str = "1F4E78",
    header_font_color: str = "FFFFFF",
    bold_header: bool = True,
    center_cells: bool = False,
) -> str:
    """Format table header background, header text and cell alignment."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        if not table.rows:
            raise ValueError("Table has no rows")

        for cell in table.rows[0].cells:
            _set_cell_shading(cell, header_background)

            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.bold = bold_header
                    run.font.color.rgb = _rgb(header_font_color)

        if center_cells:
            for row in table.rows:
                for cell in row.cells:
                    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

                    for paragraph in cell.paragraphs:
                        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_table_borders(
    file_path: str,
    table_index: int,
    color: str = "000000",
    size: int = 6,
) -> str:
    """Set borders for every cell in a table."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        for row in table.rows:
            for cell in row.cells:
                _set_cell_border(cell, color, str(size))

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_merge_table_cells(
    file_path: str,
    table_index: int,
    start_row: int,
    start_column: int,
    end_row: int,
    end_column: int,
) -> str:
    """Merge a rectangular range of table cells."""
    def operation():
        document = _load_document(file_path)
        table = _get_table(document, table_index)

        table.cell(
            start_row,
            start_column,
        ).merge(
            table.cell(end_row, end_column)
        )

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# IMAGE MANAGEMENT
# ============================================================

@tool
async def word_add_image(
    file_path: str,
    image_path: str,
    width_inches: float = 4.0,
    paragraph_index: Optional[int] = None,
) -> str:
    """Insert an image into a document, optionally into an existing paragraph."""
    def operation():
        document = _load_document(file_path)
        image = Path(image_path).expanduser()

        if not image.exists():
            raise FileNotFoundError(image)

        if paragraph_index is None:
            paragraph = document.add_paragraph()
        else:
            paragraph = _get_paragraph(document, paragraph_index)

        paragraph.add_run().add_picture(
            str(image),
            width=Inches(width_inches),
        )

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_resize_image(
    file_path: str,
    image_index: int,
    width_inches: float,
) -> str:
    """Resize an inline image by its zero-based index."""
    def operation():
        document = _load_document(file_path)

        if image_index < 0 or image_index >= len(document.inline_shapes):
            raise IndexError("Invalid image index")

        document.inline_shapes[image_index].width = Inches(width_inches)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_delete_image(
    file_path: str,
    image_index: int,
) -> str:
    """Delete an inline image by its zero-based index."""
    def operation():
        document = _load_document(file_path)

        if image_index < 0 or image_index >= len(document.inline_shapes):
            raise IndexError("Invalid image index")

        shape = document.inline_shapes[image_index]
        shape._inline.getparent().remove(shape._inline)

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# HEADER AND FOOTER
# ============================================================

@tool
async def word_set_header(
    file_path: str,
    text: str,
) -> str:
    """Set the header text for every section."""
    def operation():
        document = _load_document(file_path)

        for section in document.sections:
            header = section.header
            paragraph = header.paragraphs[0]
            paragraph.clear()
            paragraph.add_run(text)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_footer(
    file_path: str,
    text: str,
) -> str:
    """Set the footer text for every section."""
    def operation():
        document = _load_document(file_path)

        for section in document.sections:
            footer = section.footer
            paragraph = footer.paragraphs[0]
            paragraph.clear()
            paragraph.add_run(text)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_page_number(
    file_path: str,
    alignment: str = "center",
) -> str:
    """Add an automatic PAGE field to the footer."""
    def operation():
        document = _load_document(file_path)

        alignments = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
        }

        if alignment.lower() not in alignments:
            raise ValueError("Alignment must be left, center or right")

        for section in document.sections:
            paragraph = section.footer.paragraphs[0]
            paragraph.clear()
            paragraph.alignment = alignments[alignment.lower()]
            _add_field(paragraph, "PAGE")

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_page_count(file_path: str) -> str:
    """Add a NUMPAGES field to the footer showing total page count."""
    def operation():
        document = _load_document(file_path)

        for section in document.sections:
            paragraph = section.footer.paragraphs[0]
            paragraph.add_run(" / ")
            _add_field(paragraph, "NUMPAGES")

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# PAGE SETTINGS
# ============================================================

@tool
async def word_set_page_size(
    file_path: str,
    width_cm: float = 21.0,
    height_cm: float = 29.7,
) -> str:
    """Set page dimensions in centimeters."""
    def operation():
        document = _load_document(file_path)

        for section in document.sections:
            section.page_width = Cm(width_cm)
            section.page_height = Cm(height_cm)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_page_orientation(
    file_path: str,
    orientation: str = "portrait",
) -> str:
    """Set page orientation to portrait or landscape."""
    def operation():
        document = _load_document(file_path)

        if orientation.lower() not in ("portrait", "landscape"):
            raise ValueError("Orientation must be portrait or landscape")

        for section in document.sections:
            width = section.page_width
            height = section.page_height

            if orientation.lower() == "landscape" and width < height:
                section.page_width = height
                section.page_height = width

            elif orientation.lower() == "portrait" and width > height:
                section.page_width = height
                section.page_height = width

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_set_page_margins(
    file_path: str,
    top_cm: float = 2.54,
    bottom_cm: float = 2.54,
    left_cm: float = 2.54,
    right_cm: float = 2.54,
) -> str:
    """Set page margins in centimeters."""
    def operation():
        document = _load_document(file_path)

        for section in document.sections:
            section.top_margin = Cm(top_cm)
            section.bottom_margin = Cm(bottom_cm)
            section.left_margin = Cm(left_cm)
            section.right_margin = Cm(right_cm)

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# HYPERLINKS
# ============================================================

@tool
async def word_add_hyperlink(
    file_path: str,
    paragraph_index: int,
    text: str,
    url: str,
) -> str:
    """Add a clickable hyperlink to an existing paragraph."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        _add_hyperlink(paragraph, text, url)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_find_hyperlinks(file_path: str) -> str:
    """Extract hyperlinks from a DOCX document."""
    def operation():
        document = _load_document(file_path)
        result = []

        for relationship in document.part.rels.values():
            if relationship.reltype.endswith("/hyperlink"):
                result.append({
                    "url": relationship.target_ref,
                    "external": relationship.is_external,
                })

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run(operation)


# ============================================================
# DOCUMENT METADATA
# ============================================================

@tool
async def word_set_metadata(
    file_path: str,
    title: Optional[str] = None,
    subject: Optional[str] = None,
    author: Optional[str] = None,
    keywords: Optional[str] = None,
    comments: Optional[str] = None,
) -> str:
    """Set document properties such as title, subject, author and keywords."""
    def operation():
        document = _load_document(file_path)
        properties = document.core_properties

        if title is not None:
            properties.title = title

        if subject is not None:
            properties.subject = subject

        if author is not None:
            properties.author = author

        if keywords is not None:
            properties.keywords = keywords

        if comments is not None:
            properties.comments = comments

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_get_metadata(file_path: str) -> str:
    """Read document metadata."""
    def operation():
        document = _load_document(file_path)
        properties = document.core_properties

        return json.dumps({
            "title": properties.title,
            "subject": properties.subject,
            "author": properties.author,
            "keywords": properties.keywords,
            "comments": properties.comments,
            "created": str(properties.created),
            "modified": str(properties.modified),
            "last_modified_by": properties.last_modified_by,
        }, ensure_ascii=False, indent=2)

    return await _run(operation)


# ============================================================
# PAGE BREAKS AND SECTIONS
# ============================================================

@tool
async def word_add_page_break(file_path: str) -> str:
    """Insert a page break at the end of the document."""
    def operation():
        document = _load_document(file_path)
        document.add_page_break()

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_add_section_break(
    file_path: str,
    break_type: str = "new_page",
) -> str:
    """Add a new section using new_page, continuous or even_page break."""
    def operation():
        document = _load_document(file_path)

        break_types = {
            "new_page": WD_SECTION.NEW_PAGE,
            "continuous": WD_SECTION.CONTINUOUS,
            "even_page": WD_SECTION.EVEN_PAGE,
        }

        if break_type not in break_types:
            raise ValueError("Invalid section break type")

        document.add_section(break_types[break_type])

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# CONTENT MANAGEMENT
# ============================================================

@tool
async def word_clear_document(file_path: str) -> str:
    """Remove all paragraphs and tables from a document body."""
    def operation():
        document = _load_document(file_path)
        body = document._element.body

        for child in list(body):
            if child.tag != qn("w:sectPr"):
                body.remove(child)

        return _save_document(document, file_path)

    return await _run(operation)


@tool
async def word_append_document(
    target_path: str,
    source_path: str,
) -> str:
    """Append paragraphs and tables from another DOCX document."""
    def operation():
        target = _load_document(target_path)
        source = _load_document(source_path)

        for element in source.element.body:
            if element.tag == qn("w:sectPr"):
                continue

            target.element.body.append(
                element.__deepcopy__({})
            )

        return _save_document(target, target_path)

    return await _run(operation)


@tool
async def word_copy_paragraph(
    file_path: str,
    paragraph_index: int,
) -> str:
    """Duplicate a paragraph and insert the copy immediately after it."""
    def operation():
        document = _load_document(file_path)
        paragraph = _get_paragraph(document, paragraph_index)

        copied_element = paragraph._p.__deepcopy__({})
        paragraph._p.addnext(copied_element)

        return _save_document(document, file_path)

    return await _run(operation)


# ============================================================
# WORD TOOLS REGISTRY
# ============================================================

WORD_TOOLS = [
    # FILE MANAGEMENT
    word_create_file,
    word_copy_file,
    word_delete_file,
    word_file_info,
    word_save_file,
    word_export_pdf,

    # DOCUMENT READING AND INSPECTION
    word_read_document,
    word_get_document_structure,
    word_get_document_statistics,
    word_inspect_document,

    # PARAGRAPH MANAGEMENT
    word_add_paragraph,
    word_insert_paragraph,
    word_edit_paragraph,
    word_delete_paragraph,
    word_get_paragraphs,
    word_find_text,
    word_replace_text,

    # HEADING MANAGEMENT
    word_add_heading,
    word_update_heading,
    word_get_headings,

    # TEXT FORMATTING
    word_format_text,
    word_format_paragraph,
    word_set_paragraph_alignment,
    word_set_paragraph_spacing,
    word_set_line_spacing,
    word_set_indent,
    word_set_font,

    # LIST MANAGEMENT
    word_add_bullet_list,
    word_add_numbered_list,
    word_add_list_item,

    # TABLE MANAGEMENT
    word_create_table,
    word_read_table,
    word_update_table_cell,
    word_add_table_row,
    word_add_table_column,
    word_delete_table_row,
    word_delete_table,
    word_format_table,
    word_set_table_borders,
    word_merge_table_cells,

    # IMAGE MANAGEMENT
    word_add_image,
    word_resize_image,
    word_delete_image,

    # HEADER AND FOOTER
    word_set_header,
    word_set_footer,
    word_add_page_number,
    word_add_page_count,

    # PAGE SETTINGS
    word_set_page_size,
    word_set_page_orientation,
    word_set_page_margins,

    # HYPERLINKS
    word_add_hyperlink,
    word_find_hyperlinks,

    # DOCUMENT METADATA
    word_set_metadata,
    word_get_metadata,

    # PAGE BREAKS AND SECTIONS
    word_add_page_break,
    word_add_section_break,

    # CONTENT MANAGEMENT
    word_clear_document,
    word_append_document,
    word_copy_paragraph,
]
