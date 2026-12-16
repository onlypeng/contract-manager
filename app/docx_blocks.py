"""Parse a DOCX into ordered blocks (paragraphs and tables) with formatting.

The flat paragraph list used for field discovery throws away table structure and
most layout, which makes a generated PDF look nothing like the original Word
file. This module keeps the parts that matter for print fidelity:

* paragraphs in document order with bold / size / alignment
* paragraph spacing (before, after) and line spacing
* first-line indent
* tables as rows of cells (with grid spans)

Only what the PDF writer can actually render is extracted — no attempt is made
to reproduce images, floating shapes or character-level styling.
"""
import xml.etree.ElementTree as ET

from .template_fields import PLACEHOLDER_RE, W

# Word stores lengths in twentieths of a point (twips).
TWIP = 20.0


def _twips(value, default=0.0):
    try:
        return int(value) / TWIP
    except (TypeError, ValueError):
        return default


def hex_color(value, default=None):
    """Convert a Word ``w:color`` value to an (r, g, b) tuple in 0..1.

    Word stores colours as six hex digits (e.g. ``3730A3``). ``auto`` and
    malformed values return ``default`` so callers can fall back to the body
    colour. The parser keeps color on each block/run; the renderer was
    previously ignoring it entirely.
    """
    if not value or not isinstance(value, str):
        return default
    text = value.strip().lstrip("#")
    if len(text) != 6:
        return default
    try:
        return (
            int(text[0:2], 16) / 255.0,
            int(text[2:4], 16) / 255.0,
            int(text[4:6], 16) / 255.0,
        )
    except ValueError:
        return default


def _text_of(element):
    """Concatenate visible text in order, keeping breaks and tabs."""
    parts = []
    for node in element.iter():
        if node.tag == W + "t":
            parts.append(node.text or "")
        elif node.tag == W + "br":
            parts.append("\n")
        elif node.tag == W + "tab":
            parts.append("\t")
    return "".join(parts)


def _run_formatting(paragraph):
    """Bold / size / colour taken from the first text-bearing run.

    A run is bold when any text run sets ``w:b`` without ``w:val="0"``, which is
    how Word marks headings in practice.
    """
    bold = False
    size = None
    color = None
    for run in paragraph.findall(f".//{W}r"):
        if run.find(W + "t") is None:
            continue
        rpr = run.find(W + "rPr")
        if rpr is None:
            continue
        bold_node = rpr.find(W + "b")
        if bold_node is not None and bold_node.get(W + "val") not in ("0", "false"):
            bold = True
        if size is None:
            sz = rpr.find(W + "sz")
            if sz is not None and sz.get(W + "val"):
                try:
                    size = int(sz.get(W + "val")) / 2
                except (TypeError, ValueError):
                    pass
        if color is None:
            clr = rpr.find(W + "color")
            if clr is not None and clr.get(W + "val"):
                color = clr.get(W + "val")
    return bold, size, color


def _collect_runs(paragraph, style_bold=False):
    """Collect per-run text with its own bold/size/color/underline.

    Word applies formatting at run granularity. Keeping it lets the renderer
    honour a half-bold heading or an inline coloured amount instead of
    flattening the whole paragraph to the first run's style.
    """
    runs = []
    for run in paragraph.findall(f".//{W}r"):
        node = run.find(W + "t")
        if node is None or not (node.text or ""):
            continue
        bold = style_bold
        size = None
        color = None
        underline = False
        rpr = run.find(W + "rPr")
        if rpr is not None:
            b = rpr.find(W + "b")
            if b is not None:
                bold = b.get(W + "val") not in ("0", "false")
            sz = rpr.find(W + "sz")
            if sz is not None and sz.get(W + "val"):
                try:
                    size = int(sz.get(W + "val")) / 2
                except (TypeError, ValueError):
                    pass
            clr = rpr.find(W + "color")
            if clr is not None and clr.get(W + "val"):
                color = clr.get(W + "val")
            u = rpr.find(W + "u")
            if u is not None and u.get(W + "val") not in ("none", "0"):
                underline = True
        runs.append({
            "text": node.text or "",
            "bold": bold,
            "size": size,
            "color": color,
            "underline": underline,
        })
    return runs


def _paragraph(block):
    text = _text_of(block)
    ppr = block.find(f"{W}pPr")
    align = None
    space_before = 0.0
    space_after = 0.0
    line_ratio = None
    indent = 0.0
    border_bottom = False
    keep_next = False
    keep_lines = False
    widow_control = True
    style = ""
    if ppr is not None:
        style_node = ppr.find(W + "pStyle")
        if style_node is not None:
            style = style_node.get(W + "val") or ""
        jc = ppr.find(W + "jc")
        if jc is not None:
            align = jc.get(W + "val")
        spacing = ppr.find(W + "spacing")
        if spacing is not None:
            space_before = _twips(spacing.get(W + "before"))
            space_after = _twips(spacing.get(W + "after"))
            line = spacing.get(W + "line")
            rule = spacing.get(W + "lineRule") or "auto"
            if line:
                try:
                    value = int(line)
                    if rule == "auto":
                        # 240 = single spacing, 360 = 1.5x
                        line_ratio = max(1.0, min(value / 240.0, 2.5))
                    else:
                        line_ratio = None  # exact spacing handled as points
                except (TypeError, ValueError):
                    pass
        ind = ppr.find(W + "ind")
        if ind is not None:
            indent = _twips(ind.get(W + "firstLine"))
        # A bottom border is how Word draws horizontal separators.
        border = ppr.find(W + "pBdr")
        if border is not None and border.find(W + "bottom") is not None:
            border_bottom = True
        # Pagination controls: keep a heading with the next paragraph, never
        # split a paragraph across pages, and avoid lone first/last lines.
        if ppr.find(W + "keepNext") is not None:
            keep_next = True
        if ppr.find(W + "keepLines") is not None:
            keep_lines = True
        widow = ppr.find(W + "widowControl")
        if widow is not None and widow.get(W + "val") in ("0", "false"):
            widow_control = False
    bold, size, color = _run_formatting(block)
    # Heading styles imply bold even when the run omits w:b.
    style_bold = style.lower().startswith("heading") or style in ("1", "2", "3")
    if style_bold:
        bold = True
    # Inline image relationship id (resolved to bytes by docx_images later).
    image_id = None
    for drawing in block.iter(W + "drawing"):
        blip = drawing.find(
            ".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
        )
        if blip is not None:
            image_id = blip.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
            )
            if image_id:
                break
    return {
        "type": "p",
        "text": text,
        "image_id": image_id,
        "runs": _collect_runs(block, style_bold),
        "align": align,
        "bold": bold,
        "size": size,
        "color": color,
        "line_ratio": line_ratio,
        "space_before": space_before,
        "space_after": space_after,
        "indent": indent,
        "border_bottom": border_bottom,
        "keep_next": keep_next,
        "keep_lines": keep_lines,
        "widow_control": widow_control,
    }


def _table(tbl):
    # Column widths from the table grid (twips). Cells may override with tcW;
    # capturing the grid gives the renderer real proportions instead of
    # splitting the page width evenly across every column.
    widths = []
    grid = tbl.find(W + "tblGrid")
    if grid is not None:
        for col in grid.findall(W + "gridCol"):
            w = _twips(col.get(W + "w"), 0.0)
            if w > 0:
                widths.append(w)
    rows = []
    for tr in tbl.findall(W + "tr"):
        cells = []
        for tc in tr.findall(W + "tc"):
            span = 1
            tcpr = tc.find(W + "tcPr")
            if tcpr is not None:
                grid_span = tcpr.find(W + "gridSpan")
                if grid_span is not None and grid_span.get(W + "val"):
                    try:
                        span = max(1, int(grid_span.get(W + "val")))
                    except (TypeError, ValueError):
                        span = 1
                # Vertically merged continuations carry no content of their own.
                merge = tcpr.find(W + "vMerge")
                if merge is not None and merge.get(W + "val") in (None, "continue"):
                    pass
            texts = []
            for paragraph in tc.findall(W + "p"):
                value = _text_of(paragraph)
                if value.strip():
                    texts.append(value)
            cells.append({"text": "\n".join(texts), "span": span})
        if cells:
            rows.append(cells)
    return {"type": "table", "rows": rows, "widths": widths}


def parse_blocks(xml):
    """Return ordered blocks for a ``word/document.xml`` string."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    body = root.find(W + "body")
    if body is None:
        return []
    blocks = []
    for child in list(body):
        if child.tag == W + "p":
            blocks.append(_paragraph(child))
        elif child.tag == W + "tbl":
            blocks.append(_table(child))
    return blocks


def _fill(text, values):
    def repl(match):
        name = match.group(1).strip()
        value = values.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            return match.group(0)
        return str(value)

    return PLACEHOLDER_RE.sub(repl, text or "")


def fill_blocks(blocks, values):
    """Replace ``{{字段}}`` markers in paragraph and cell text.

    Dynamic table rows are expanded first (DOCX templates only), so the
    scalar pass below only sees rows that were produced from the table data.
    """
    # Imported lazily: table_fields reuses the marker regex from template_fields.
    from .table_fields import expand_table_blocks

    blocks = expand_table_blocks(blocks, values or {})
    filled = []
    for block in blocks:
        if block.get("type") == "table":
            rows = []
            for row in block.get("rows", []):
                rows.append([
                    {**cell, "text": _fill(cell.get("text", ""), values)}
                    for cell in row
                ])
            filled.append({**block, "rows": rows})
        else:
            block = {**block, "text": _fill(block.get("text", ""), values)}
            runs = block.get("runs")
            if runs:
                # Fill each run; a placeholder must never span runs in Word,
                # so per-run substitution preserves the surrounding styling.
                block["runs"] = [
                    {**run, "text": _fill(run.get("text", ""), values)}
                    for run in runs
                ]
            filled.append(block)
    return filled
