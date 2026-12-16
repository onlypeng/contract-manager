"""Render a contract body into a printable PDF.

Two inputs are supported: ordered DOCX blocks (paragraphs + tables, with
formatting) and the flat paragraph list produced for PDF/DOC sources. Layout
follows Word closely enough for a contract: bold headings, paragraph spacing,
line spacing, first-line indent and bordered tables.
"""
from .docx_blocks import hex_color
from .pdf_writer import (
    FONT_REGULAR, MARGIN, PAGE_WIDTH, PageBuilder, text_width, wrap,
)

BODY = (0.09, 0.13, 0.20)
CELL_BORDER = (0.62, 0.66, 0.72)
CELL_SIZE = 10.0
CELL_LINE = 1.35
CELL_PAD = 4.0
DEFAULT_SIZE = 10.5
MAX_SIZE = 26.0
MIN_SIZE = 7.0


def _align(value):
    """Map Word alignment values to what the writer understands."""
    if value == "center":
        return "center"
    if value in ("right", "end"):
        return "right"
    # 'both' / 'distribute' fall back to left: true justification needs
    # per-character spacing, which the minimal writer does not do.
    return "left"


def _clamp(value, low, high, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(number, high))


def _draw_table(builder, rows, widths=None):
    """Draw a bordered table; one row never splits across pages."""
    if not rows:
        return
    columns = max(
        sum(max(1, int(cell.get("span") or 1)) for cell in row) for row in rows
    )
    if columns <= 0:
        return
    if widths and len(widths) >= columns:
        total = sum(widths[:columns]) or 1.0
        unit = builder.content_width / total
        boundaries = [0.0]
        for w in widths[:columns]:
            boundaries.append(boundaries[-1] + w * unit)
    else:
        boundaries = [i * (builder.content_width / columns)
                      for i in range(columns + 1)]

    def width_at(start_col, span):
        return boundaries[min(columns, start_col + span)] - boundaries[start_col]

    for row in rows:
        prepared = []
        max_lines = 1
        col = 0
        for cell in row:
            span = max(1, min(int(cell.get("span") or 1), columns - col))
            available = width_at(col, span) - CELL_PAD * 2
            lines = []
            for hard_line in str(cell.get("text") or "").split("\n"):
                lines.extend(wrap(hard_line, CELL_SIZE, max(12.0, available)))
            if not lines:
                lines = [""]
            max_lines = max(max_lines, len(lines))
            prepared.append((span, lines))
            col += span

        row_height = max_lines * CELL_SIZE * CELL_LINE + CELL_PAD * 2
        builder.ensure(row_height)
        top = builder.y
        x = MARGIN
        col = 0
        for span, lines in prepared:
            width = width_at(col, span)
            builder.rect(x, top - row_height, width, row_height,
                         stroke=CELL_BORDER)
            baseline = top - CELL_PAD - CELL_SIZE
            for line in lines:
                if line:
                    builder.text_at(x + CELL_PAD, baseline, line,
                                    size=CELL_SIZE, font=FONT_REGULAR,
                                    color=BODY)
                baseline -= CELL_SIZE * CELL_LINE
            x += width
            col += span
        builder.y -= row_height
    builder.space(8)


def _draw_paragraph(builder, block):
    text = block.get("text") or ""
    after = block.get("space_after")
    if not text.strip():
        if block.get("border_bottom"):
            builder.ensure(6)
            builder.rule(MARGIN, builder.y, PAGE_WIDTH - MARGIN, builder.y,
                         color=(0.78, 0.82, 0.98))
            builder.space(8)
        else:
            builder.space(_clamp(after, 0, 24, 6) if after else 6)
        return
    size = _clamp(block.get("size") or DEFAULT_SIZE, MIN_SIZE, MAX_SIZE,
                  DEFAULT_SIZE)
    before = _clamp(block.get("space_before"), 0, 30, 0)
    color = hex_color(block.get("color"), BODY)
    builder.text(
        text,
        size=size,
        align=_align(block.get("align")),
        color=color,
        line_ratio=_clamp(block.get("line_ratio") or 1.4, 1.0, 2.5, 1.4),
        space_after=_clamp(after, 0, 24, 6) if after is not None else 6,
        space_before=before,
        bold=bool(block.get("bold")),
        indent=_clamp(block.get("indent"), 0, 80, 0),
    )
    if block.get("border_bottom"):
        builder.rule(MARGIN, builder.y + 2, PAGE_WIDTH - MARGIN,
                     builder.y + 2, color=(0.78, 0.82, 0.98))


def _needs_title(blocks):
    """A template with its own centred title does not need ours on top."""
    for block in blocks:
        if block.get("type") == "table":
            return True
        if (block.get("text") or "").strip():
            return block.get("align") != "center"
    return True


def build_contract_pdf(blocks, title=None):
    """Render ordered blocks (paragraphs and tables) into PDF bytes."""
    builder = PageBuilder()
    if title and _needs_title(blocks):
        builder.text(title, size=16, align="center", color=BODY, space_after=10)
    for block in blocks:
        if block.get("type") == "table":
            _draw_table(builder, block.get("rows") or [], widths=block.get("widths"))
        else:
            _draw_paragraph(builder, block)
    return builder.build()


def build_contract_pdf_from_paragraphs(paragraphs, title=None):
    """Render the flat paragraph list used by PDF / DOC sources."""
    builder = PageBuilder()
    if title:
        builder.text(title, size=16, align="center", color=BODY, space_after=10)
    for paragraph in paragraphs:
        _draw_paragraph(builder, {
            "text": paragraph.get("text") or "",
            "align": paragraph.get("align"),
            "bold": paragraph.get("bold"),
            "size": paragraph.get("size"),
        })
    return builder.build()
