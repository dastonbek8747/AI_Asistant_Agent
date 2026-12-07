from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

from pathlib import Path
from typing import Optional

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.chart.data import CategoryChartData

from langchain_core.tools import tool


# ============================================================
# CONFIGURATION
# ============================================================

POWERPOINT_OUTPUT_DIR = Path("../static/creating_files/powerpoint")
POWERPOINT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# CORE HELPERS
# ============================================================

def _resolve_path(file_path: str) -> Path:
    path = Path(file_path).expanduser()

    if not path.is_absolute():
        path = POWERPOINT_OUTPUT_DIR / path

    if path.suffix.lower() != ".pptx":
        path = path.with_suffix(".pptx")

    return path


def _load_presentation(file_path: str):
    path = _resolve_path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"PowerPoint file not found: {path}")

    return Presentation(str(path))


def _save_presentation(presentation, file_path: str):
    path = _resolve_path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(str(path))
    return str(path.resolve())


def _get_slide(presentation, slide_index: int):
    if slide_index < 0 or slide_index >= len(presentation.slides):
        raise IndexError(f"Slide index {slide_index} does not exist")

    return presentation.slides[slide_index]


def _get_shape(slide, shape_index: int):
    if shape_index < 0 or shape_index >= len(slide.shapes):
        raise IndexError(f"Shape index {shape_index} does not exist")

    return slide.shapes[shape_index]


def _rgb(color: str):
    color = color.replace("#", "").strip()

    if len(color) != 6:
        raise ValueError("Color must be HEX, e.g. FF0000")

    return RGBColor(
        int(color[0:2], 16),
        int(color[2:4], 16),
        int(color[4:6], 16),
    )


def _alignment(value: str):
    alignments = {
        "left": PP_ALIGN.LEFT,
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
        "justify": PP_ALIGN.JUSTIFY,
    }

    if value.lower() not in alignments:
        raise ValueError("Alignment must be left, center, right or justify")

    return alignments[value.lower()]


def _run_in_thread(function, *args, **kwargs):
    return asyncio.to_thread(function, *args, **kwargs)


def _shape_text(shape) -> str:
    if not shape.has_text_frame:
        return ""

    return "\n".join(
        paragraph.text
        for paragraph in shape.text_frame.paragraphs
    )


def _find_layout(presentation, layout_name: str):
    for index, layout in enumerate(presentation.slide_layouts):
        if layout.name.lower() == layout_name.lower():
            return index

    raise ValueError(
        f"Layout '{layout_name}' not found. "
        f"Available: {[layout.name for layout in presentation.slide_layouts]}"
    )


# ============================================================
# FILE MANAGEMENT
# ============================================================

@tool
async def ppt_create_file(
    file_path: str,
    title: str = "",
) -> str:
    """Create a new PowerPoint presentation, optionally with a title slide."""
    def operation():
        path = _resolve_path(file_path)

        if path.exists():
            raise FileExistsError(f"File already exists: {path}")

        path.parent.mkdir(parents=True, exist_ok=True)

        presentation = Presentation()

        if title:
            slide = presentation.slides.add_slide(
                presentation.slide_layouts[0]
            )

            if slide.shapes.title:
                slide.shapes.title.text = title

            if len(slide.placeholders) > 1:
                slide.placeholders[1].text = "Created with AI"

        presentation.save(str(path))
        return f"Presentation created: {path.resolve()}"

    return await _run_in_thread(operation)


@tool
async def ppt_copy_file(
    source_path: str,
    destination_path: str,
) -> str:
    """Copy an existing PPTX file."""
    def operation():
        source = _resolve_path(source_path)
        destination = _resolve_path(destination_path)

        if not source.exists():
            raise FileNotFoundError(source)

        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

        return f"Presentation copied: {destination.resolve()}"

    return await _run_in_thread(operation)


@tool
async def ppt_delete_file(file_path: str) -> str:
    """Delete a PPTX file. This action cannot be undone."""
    def operation():
        path = _resolve_path(file_path)

        if not path.exists():
            raise FileNotFoundError(path)

        path.unlink()
        return f"Deleted: {path}"

    return await _run_in_thread(operation)


@tool
async def ppt_file_info(file_path: str) -> str:
    """Get file name, size and modification information."""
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
            "modified_timestamp": stat.st_mtime,
        }, ensure_ascii=False, indent=2)

    return await _run_in_thread(operation)


@tool
async def ppt_save_file(file_path: str) -> str:
    """Open and save an existing PowerPoint presentation."""
    def operation():
        presentation = _load_presentation(file_path)
        path = _save_presentation(presentation, file_path)
        return f"Presentation saved: {path}"

    return await _run_in_thread(operation)


@tool
async def ppt_export_pdf(file_path: str) -> str:
    """Export PPTX to PDF using LibreOffice installed on the system."""
    def operation():
        source = _resolve_path(file_path)

        if not source.exists():
            raise FileNotFoundError(source)

        result = subprocess.run(
            [
                "libreoffice",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(source.parent),
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )

        pdf_path = source.with_suffix(".pdf")

        if result.returncode != 0 or not pdf_path.exists():
            raise RuntimeError(
                result.stderr or result.stdout or "PDF export failed"
            )

        return f"PDF exported: {pdf_path.resolve()}"

    return await _run_in_thread(operation)


# ============================================================
# PRESENTATION INSPECTION
# ============================================================

@tool
async def ppt_read_presentation(file_path: str) -> str:
    """Read all text from every slide in a presentation."""
    def operation():
        presentation = _load_presentation(file_path)
        result = []

        for slide_index, slide in enumerate(presentation.slides):
            result.append(f"\n===== SLIDE {slide_index} =====")

            for shape in slide.shapes:
                text = _shape_text(shape)

                if text.strip():
                    result.append(text)

                if shape.has_table:
                    for row in shape.table.rows:
                        result.append(
                            " | ".join(cell.text for cell in row.cells)
                        )

        return "\n".join(result) or "Presentation has no readable text."

    return await _run_in_thread(operation)


@tool
async def ppt_get_presentation_info(file_path: str) -> str:
    """Get presentation dimensions, slide count and layout information."""
    def operation():
        presentation = _load_presentation(file_path)

        return json.dumps({
            "slide_count": len(presentation.slides),
            "slide_width_inches": round(
                presentation.slide_width / 914400, 2
            ),
            "slide_height_inches": round(
                presentation.slide_height / 914400, 2
            ),
            "layouts": [
                layout.name
                for layout in presentation.slide_layouts
            ],
        }, ensure_ascii=False, indent=2)

    return await _run_in_thread(operation)


@tool
async def ppt_get_slide_text(
    file_path: str,
    slide_index: int,
) -> str:
    """Read text and tables from one slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        result = []

        for shape_index, shape in enumerate(slide.shapes):
            text = _shape_text(shape)

            if text.strip():
                result.append({
                    "shape_index": shape_index,
                    "text": text,
                })

            if shape.has_table:
                result.append({
                    "shape_index": shape_index,
                    "table": [
                        [cell.text for cell in row.cells]
                        for row in shape.table.rows
                    ],
                })

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run_in_thread(operation)


@tool
async def ppt_get_shape_info(
    file_path: str,
    slide_index: int,
) -> str:
    """Inspect every shape on a slide, including type, text and position."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        result = []

        for index, shape in enumerate(slide.shapes):
            result.append({
                "shape_index": index,
                "name": shape.name,
                "shape_type": str(shape.shape_type),
                "text": _shape_text(shape),
                "left_inches": round(shape.left / 914400, 2),
                "top_inches": round(shape.top / 914400, 2),
                "width_inches": round(shape.width / 914400, 2),
                "height_inches": round(shape.height / 914400, 2),
                "has_text_frame": shape.has_text_frame,
                "has_table": shape.has_table,
                "has_chart": shape.has_chart,
            })

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run_in_thread(operation)


@tool
async def ppt_get_slide_count(file_path: str) -> str:
    """Return the number of slides in a presentation."""
    def operation():
        presentation = _load_presentation(file_path)
        return str(len(presentation.slides))

    return await _run_in_thread(operation)


# ============================================================
# SLIDE MANAGEMENT
# ============================================================

@tool
async def ppt_add_slide(
    file_path: str,
    layout_name: str = "Title and Content",
    title: str = "",
) -> str:
    """Add a slide using a layout name and optionally set its title."""
    def operation():
        presentation = _load_presentation(file_path)
        layout_index = _find_layout(presentation, layout_name)

        slide = presentation.slides.add_slide(
            presentation.slide_layouts[layout_index]
        )

        if title and slide.shapes.title:
            slide.shapes.title.text = title

        path = _save_presentation(presentation, file_path)

        return json.dumps({
            "message": "Slide added",
            "slide_index": len(presentation.slides) - 1,
            "layout": layout_name,
            "file": path,
        }, ensure_ascii=False)

    return await _run_in_thread(operation)


@tool
async def ppt_delete_slide(
    file_path: str,
    slide_index: int,
) -> str:
    """Delete a slide by its zero-based index."""
    def operation():
        presentation = _load_presentation(file_path)

        if slide_index < 0 or slide_index >= len(presentation.slides):
            raise IndexError("Invalid slide index")

        slide_id = presentation.slides._sldIdLst[slide_index]
        presentation.slides._sldIdLst.remove(slide_id)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_move_slide(
    file_path: str,
    slide_index: int,
    new_index: int,
) -> str:
    """Move a slide to a new zero-based position."""
    def operation():
        presentation = _load_presentation(file_path)
        slides = presentation.slides._sldIdLst

        if not 0 <= slide_index < len(slides):
            raise IndexError("Invalid source slide index")

        if not 0 <= new_index < len(slides):
            raise IndexError("Invalid destination slide index")

        slide_id = slides[slide_index]
        slides.remove(slide_id)
        slides.insert(new_index, slide_id)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_set_slide_layout(
    file_path: str,
    slide_index: int,
    layout_name: str,
) -> str:
    """Apply a slide layout by name."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        layout_index = _find_layout(presentation, layout_name)

        slide_id = slide.slide_id
        new_layout = presentation.slide_layouts[layout_index]

        # Change the slide's layout relationship.
        slide._element.get_or_add_cSld()
        slide.slide_layout = new_layout

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# TEXT AND PLACEHOLDER MANAGEMENT
# ============================================================

@tool
async def ppt_add_text(
    file_path: str,
    slide_index: int,
    text: str,
    left_inches: float = 1.0,
    top_inches: float = 2.0,
    width_inches: float = 8.0,
    height_inches: float = 1.0,
    font_size: float = 24,
    bold: bool = False,
    color: str = "000000",
    font_name: str = "Arial",
    alignment: str = "left",
) -> str:
    """Add a formatted text box to a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        textbox = slide.shapes.add_textbox(
            Inches(left_inches),
            Inches(top_inches),
            Inches(width_inches),
            Inches(height_inches),
        )

        paragraph = textbox.text_frame.paragraphs[0]
        paragraph.alignment = _alignment(alignment)

        run = paragraph.add_run()
        run.text = text
        run.font.name = font_name
        run.font.size = Pt(font_size)
        run.font.bold = bold
        run.font.color.rgb = _rgb(color)

        path = _save_presentation(presentation, file_path)

        return json.dumps({
            "message": "Text added",
            "shape_index": len(slide.shapes) - 1,
            "file": path,
        }, ensure_ascii=False)

    return await _run_in_thread(operation)


@tool
async def ppt_edit_text(
    file_path: str,
    slide_index: int,
    shape_index: int,
    new_text: str,
) -> str:
    """Replace the text of an existing text shape."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_text_frame:
            raise ValueError("Selected shape does not contain text")

        shape.text_frame.clear()
        shape.text_frame.paragraphs[0].text = new_text

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_add_bullet_list(
    file_path: str,
    slide_index: int,
    items: list[str],
    left_inches: float = 1.0,
    top_inches: float = 2.0,
    width_inches: float = 8.0,
    height_inches: float = 4.5,
    font_size: float = 22,
) -> str:
    """Add a bullet list in a text box."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        textbox = slide.shapes.add_textbox(
            Inches(left_inches),
            Inches(top_inches),
            Inches(width_inches),
            Inches(height_inches),
        )

        frame = textbox.text_frame
        frame.clear()

        for index, item in enumerate(items):
            paragraph = (
                frame.paragraphs[0]
                if index == 0
                else frame.add_paragraph()
            )

            paragraph.text = item
            paragraph.level = 0
            paragraph.font.size = Pt(font_size)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_format_text(
    file_path: str,
    slide_index: int,
    shape_index: int,
    font_size: Optional[float] = None,
    font_name: Optional[str] = None,
    bold: Optional[bool] = None,
    italic: Optional[bool] = None,
    color: Optional[str] = None,
) -> str:
    """Format all text runs inside a shape."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_text_frame:
            raise ValueError("Shape has no text frame")

        for paragraph in shape.text_frame.paragraphs:
            for run in paragraph.runs:
                if font_size is not None:
                    run.font.size = Pt(font_size)

                if font_name is not None:
                    run.font.name = font_name

                if bold is not None:
                    run.font.bold = bold

                if italic is not None:
                    run.font.italic = italic

                if color is not None:
                    run.font.color.rgb = _rgb(color)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_set_text_alignment(
    file_path: str,
    slide_index: int,
    shape_index: int,
    alignment: str = "left",
    vertical_alignment: str = "middle",
) -> str:
    """Set horizontal and vertical alignment of a text box."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_text_frame:
            raise ValueError("Shape has no text frame")

        shape.text_frame.paragraphs[0].alignment = _alignment(alignment)

        vertical_values = {
            "top": MSO_ANCHOR.TOP,
            "middle": MSO_ANCHOR.MIDDLE,
            "bottom": MSO_ANCHOR.BOTTOM,
        }

        if vertical_alignment.lower() not in vertical_values:
            raise ValueError("Vertical alignment must be top, middle or bottom")

        shape.text_frame.vertical_anchor = vertical_values[
            vertical_alignment.lower()
        ]

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# SHAPE MANAGEMENT
# ============================================================

@tool
async def ppt_add_shape(
    file_path: str,
    slide_index: int,
    shape_type: str = "RECTANGLE",
    left_inches: float = 1.0,
    top_inches: float = 1.0,
    width_inches: float = 2.0,
    height_inches: float = 1.0,
    fill_color: str = "4472C4",
    line_color: str = "000000",
) -> str:
    """Add a geometric shape using a supported MSO_SHAPE name."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        try:
            shape_enum = getattr(MSO_SHAPE, shape_type.upper())
        except AttributeError:
            raise ValueError(f"Unsupported shape type: {shape_type}")

        shape = slide.shapes.add_shape(
            shape_enum,
            Inches(left_inches),
            Inches(top_inches),
            Inches(width_inches),
            Inches(height_inches),
        )

        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(fill_color)
        shape.line.color.rgb = _rgb(line_color)

        path = _save_presentation(presentation, file_path)

        return json.dumps({
            "message": "Shape added",
            "shape_index": len(slide.shapes) - 1,
            "file": path,
        }, ensure_ascii=False)

    return await _run_in_thread(operation)


@tool
async def ppt_add_line(
    file_path: str,
    slide_index: int,
    start_x_inches: float,
    start_y_inches: float,
    end_x_inches: float,
    end_y_inches: float,
    color: str = "000000",
    width_pt: float = 2,
) -> str:
    """Draw a straight connector line on a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        line = slide.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT,
            Inches(start_x_inches),
            Inches(start_y_inches),
            Inches(end_x_inches),
            Inches(end_y_inches),
        )

        line.line.color.rgb = _rgb(color)
        line.line.width = Pt(width_pt)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_delete_shape(
    file_path: str,
    slide_index: int,
    shape_index: int,
) -> str:
    """Delete a shape from a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        shape._element.getparent().remove(shape._element)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_set_shape_position(
    file_path: str,
    slide_index: int,
    shape_index: int,
    left_inches: Optional[float] = None,
    top_inches: Optional[float] = None,
    width_inches: Optional[float] = None,
    height_inches: Optional[float] = None,
) -> str:
    """Change the position and dimensions of a shape."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if left_inches is not None:
            shape.left = Inches(left_inches)

        if top_inches is not None:
            shape.top = Inches(top_inches)

        if width_inches is not None:
            shape.width = Inches(width_inches)

        if height_inches is not None:
            shape.height = Inches(height_inches)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# IMAGE MANAGEMENT
# ============================================================

@tool
async def ppt_add_image(
    file_path: str,
    slide_index: int,
    image_path: str,
    left_inches: float = 1.0,
    top_inches: float = 1.0,
    width_inches: Optional[float] = None,
    height_inches: Optional[float] = None,
) -> str:
    """Insert an image into a slide, optionally setting its dimensions."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        image = Path(image_path).expanduser()

        if not image.exists():
            raise FileNotFoundError(image)

        kwargs = {}

        if width_inches is not None:
            kwargs["width"] = Inches(width_inches)

        if height_inches is not None:
            kwargs["height"] = Inches(height_inches)

        slide.shapes.add_picture(
            str(image),
            Inches(left_inches),
            Inches(top_inches),
            **kwargs,
        )

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# TABLE MANAGEMENT
# ============================================================

@tool
async def ppt_add_table(
    file_path: str,
    slide_index: int,
    rows: int,
    columns: int,
    data: Optional[list[list[str]]] = None,
    left_inches: float = 0.5,
    top_inches: float = 1.5,
    width_inches: float = 9.0,
    height_inches: float = 4.5,
) -> str:
    """Add a table to a slide and optionally populate it with data."""
    def operation():
        if rows < 1 or columns < 1:
            raise ValueError("Rows and columns must be positive")

        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        table_shape = slide.shapes.add_table(
            rows,
            columns,
            Inches(left_inches),
            Inches(top_inches),
            Inches(width_inches),
            Inches(height_inches),
        )

        table = table_shape.table

        if data:
            for row_index, row_data in enumerate(data[:rows]):
                for col_index, value in enumerate(row_data[:columns]):
                    table.cell(row_index, col_index).text = str(value)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_read_table(
    file_path: str,
    slide_index: int,
    shape_index: int,
) -> str:
    """Read all cells from a table shape."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_table:
            raise ValueError("Selected shape is not a table")

        table = shape.table

        result = [
            [cell.text for cell in row.cells]
            for row in table.rows
        ]

        return json.dumps(result, ensure_ascii=False, indent=2)

    return await _run_in_thread(operation)


@tool
async def ppt_update_table_cell(
    file_path: str,
    slide_index: int,
    shape_index: int,
    row_index: int,
    column_index: int,
    text: str,
) -> str:
    """Update the text in one PowerPoint table cell."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_table:
            raise ValueError("Selected shape is not a table")

        shape.table.cell(row_index, column_index).text = text

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_format_table(
    file_path: str,
    slide_index: int,
    shape_index: int,
    header_background: str = "1F4E78",
    header_font_color: str = "FFFFFF",
    body_font_size: float = 14,
    header_font_size: float = 15,
) -> str:
    """Format table header and body text."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_table:
            raise ValueError("Selected shape is not a table")

        table = shape.table

        for row_index, row in enumerate(table.rows):
            for cell in row.cells:
                for paragraph in cell.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if row_index == 0:
                            run.font.bold = True
                            run.font.size = Pt(header_font_size)
                            run.font.color.rgb = _rgb(header_font_color)
                            cell.fill.solid()
                            cell.fill.fore_color.rgb = _rgb(header_background)
                        else:
                            run.font.size = Pt(body_font_size)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# CHART MANAGEMENT
# ============================================================

@tool
async def ppt_add_chart(
    file_path: str,
    slide_index: int,
    chart_type: str,
    categories: list[str],
    series: list[dict],
    left_inches: float = 1.0,
    top_inches: float = 1.5,
    width_inches: float = 8.0,
    height_inches: float = 4.5,
    chart_title: str = "",
) -> str:
    """Add a chart. Series format: [{'name':'Sales','values':[10,20,30]}]."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        chart_types = {
            "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "bar": XL_CHART_TYPE.BAR_CLUSTERED,
            "line": XL_CHART_TYPE.LINE,
            "pie": XL_CHART_TYPE.PIE,
            "doughnut": XL_CHART_TYPE.DOUGHNUT,
            "area": XL_CHART_TYPE.AREA,
            "scatter": XL_CHART_TYPE.XY_SCATTER,
        }

        if chart_type.lower() not in chart_types:
            raise ValueError(
                f"Chart type must be one of: {list(chart_types)}"
            )

        chart_data = CategoryChartData()
        chart_data.categories = categories

        for item in series:
            name = item.get("name")
            values = item.get("values")

            if not name or values is None:
                raise ValueError("Each series needs name and values")

            if len(values) != len(categories):
                raise ValueError(
                    f"Series '{name}' must have {len(categories)} values"
                )

            chart_data.add_series(name, values)

        chart_shape = slide.shapes.add_chart(
            chart_types[chart_type.lower()],
            Inches(left_inches),
            Inches(top_inches),
            Inches(width_inches),
            Inches(height_inches),
            chart_data,
        )

        chart = chart_shape.chart

        if chart_title:
            chart.has_title = True
            chart.chart_title.text_frame.text = chart_title

        if chart.has_legend:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_delete_chart(
    file_path: str,
    slide_index: int,
    shape_index: int,
) -> str:
    """Delete a chart from a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_chart:
            raise ValueError("Selected shape is not a chart")

        shape._element.getparent().remove(shape._element)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# SLIDE DESIGN AND BACKGROUND
# ============================================================

@tool
async def ppt_set_slide_background(
    file_path: str,
    slide_index: int,
    color: str,
) -> str:
    """Set a solid background color for a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(color)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_set_slide_size(
    file_path: str,
    width_inches: float = 13.333,
    height_inches: float = 7.5,
) -> str:
    """Set presentation slide dimensions in inches."""
    def operation():
        presentation = _load_presentation(file_path)

        if width_inches <= 0 or height_inches <= 0:
            raise ValueError("Slide dimensions must be positive")

        presentation.slide_width = Inches(width_inches)
        presentation.slide_height = Inches(height_inches)

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# HYPERLINKS
# ============================================================

@tool
async def ppt_add_hyperlink(
    file_path: str,
    slide_index: int,
    shape_index: int,
    url: str,
) -> str:
    """Add a hyperlink to all text runs in a selected shape."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)
        shape = _get_shape(slide, shape_index)

        if not shape.has_text_frame:
            raise ValueError("Selected shape has no text")

        for paragraph in shape.text_frame.paragraphs:
            for run in paragraph.runs:
                run.hyperlink.address = url

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


# ============================================================
# SPEAKER NOTES
# ============================================================

@tool
async def ppt_set_speaker_notes(
    file_path: str,
    slide_index: int,
    notes: str,
) -> str:
    """Set speaker notes for a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        notes_slide = slide.notes_slide
        notes_slide.notes_text_frame.text = notes

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_get_speaker_notes(
    file_path: str,
    slide_index: int,
) -> str:
    """Read speaker notes from a slide."""
    def operation():
        presentation = _load_presentation(file_path)
        slide = _get_slide(presentation, slide_index)

        return slide.notes_slide.notes_text_frame.text

    return await _run_in_thread(operation)


# ============================================================
# PRESENTATION PROPERTIES
# ============================================================

@tool
async def ppt_set_metadata(
    file_path: str,
    title: Optional[str] = None,
    subject: Optional[str] = None,
    author: Optional[str] = None,
    keywords: Optional[str] = None,
    comments: Optional[str] = None,
) -> str:
    """Set PowerPoint presentation metadata."""
    def operation():
        presentation = _load_presentation(file_path)
        properties = presentation.core_properties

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

        return _save_presentation(presentation, file_path)

    return await _run_in_thread(operation)


@tool
async def ppt_get_metadata(file_path: str) -> str:
    """Read presentation metadata."""
    def operation():
        presentation = _load_presentation(file_path)
        properties = presentation.core_properties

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

    return await _run_in_thread(operation)


# ============================================================
# POWERPOINT TOOLS REGISTRY
# ============================================================

POWERPOINT_TOOLS = [
    # FILE MANAGEMENT
    ppt_create_file,
    ppt_copy_file,
    ppt_delete_file,
    ppt_file_info,
    ppt_save_file,
    ppt_export_pdf,

    # PRESENTATION INSPECTION
    ppt_read_presentation,
    ppt_get_presentation_info,
    ppt_get_slide_text,
    ppt_get_shape_info,
    ppt_get_slide_count,

    # SLIDE MANAGEMENT
    ppt_add_slide,
    ppt_delete_slide,
    ppt_move_slide,
    ppt_set_slide_layout,

    # TEXT MANAGEMENT
    ppt_add_text,
    ppt_edit_text,
    ppt_add_bullet_list,
    ppt_format_text,
    ppt_set_text_alignment,

    # SHAPE MANAGEMENT
    ppt_add_shape,
    ppt_add_line,
    ppt_delete_shape,
    ppt_set_shape_position,

    # IMAGE MANAGEMENT
    ppt_add_image,

    # TABLE MANAGEMENT
    ppt_add_table,
    ppt_read_table,
    ppt_update_table_cell,
    ppt_format_table,

    # CHART MANAGEMENT
    ppt_add_chart,
    ppt_delete_chart,

    # SLIDE DESIGN
    ppt_set_slide_background,
    ppt_set_slide_size,

    # HYPERLINKS
    ppt_add_hyperlink,

    # SPEAKER NOTES
    ppt_set_speaker_notes,
    ppt_get_speaker_notes,

    # METADATA
    ppt_set_metadata,
    ppt_get_metadata,
]