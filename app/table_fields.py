"""Dynamic table rows for DOCX contract templates.

A normal ``{{字段}}`` placeholder fills one value into one spot. Contracts also
need repeating rows (service items, payment schedules, delivery lists), so this
module adds a small, explicit syntax:

* put ``{{表格:表格名}}`` anywhere in the row that should repeat;
* in that same row use ``{{列:列名}}`` (or a plain ``{{列名}}``) for each cell;
* send ``values["表格名"]`` as a list of row objects when rendering.

The marker row itself is a layout prototype: it is replaced by one row per data
record, keeping the original cell widths, borders and text formatting. Only
DOCX templates support dynamic rows; static tables in DOC/PDF are preserved by
the layout engine but cannot grow or shrink.
"""
import re
from xml.sax.saxutils import escape as xml_escape, unescape as xml_unescape

from .template_fields import PLACEHOLDER_RE
from .template_vars import is_system

# ``表格`` / ``table`` and ``列`` / ``col`` / ``column`` are accepted so an
# English Word template works too. Both ASCII and full-width colons are valid.
TABLE_MARKER_RE = re.compile(
    r"\{\{\s*(?:表格|table)\s*[:：]\s*([^{}]{1,80}?)\s*\}\}", re.I
)
COLUMN_MARKER_RE = re.compile(
    r"\{\{\s*(?:列|col|column)\s*[:：]\s*([^{}]{1,80}?)\s*\}\}", re.I
)

# Raw OOXML fragments. String-level rewriting (instead of ElementTree) keeps
# every namespace prefix, rsid attribute and run property exactly as Word made
# them, which matters for WPS-faithful output.
TABLE_RE = re.compile(r"<w:tbl(?:\s[^>]*)?>.*?</w:tbl>", re.S)
ROW_RE = re.compile(r"<w:tr(?:\s[^>]*)?>.*?</w:tr>", re.S)
TEXT_NODE_RE = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)", re.S)


def _visible_text(xml):
    """Return the human-readable text of an OOXML fragment."""
    return "".join(
        xml_unescape(match.group(2))
        for match in TEXT_NODE_RE.finditer(xml or "")
    )


def _map_text_nodes(xml, transform):
    """Apply ``transform`` to each ``<w:t>`` value, preserving its tag/style."""
    def replace(match):
        value = xml_unescape(match.group(2))
        return match.group(1) + xml_escape(transform(value)) + match.group(3)

    return TEXT_NODE_RE.sub(replace, xml or "")


def _clean(value):
    return str(value or "").strip()


def _as_string(value):
    """Text values are escaped by ``_map_text_nodes``; here just normalise."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _fill_markers(text, record, values):
    """Replace table/column markers and plain placeholders in one text node.

    ``record`` (one data row) wins over ``values`` (global scalar variables).
    Unfilled plain placeholders stay visible, matching the normal template
    behaviour; empty table columns are intentionally blank so the output has
    no leftover markup.
    """
    text = TABLE_MARKER_RE.sub("", text or "")

    def column(match):
        return _as_string(record.get(_clean(match.group(1)), ""))

    text = COLUMN_MARKER_RE.sub(column, text)

    def scalar(match):
        name = _clean(match.group(1))
        if name in record:
            return _as_string(record.get(name, ""))
        if name in values and not isinstance(values[name], (list, dict)):
            return _as_string(values[name])
        return match.group(0)

    return PLACEHOLDER_RE.sub(scalar, text)


def parse_table_fields(xml):
    """Discover dynamic tables in a DOCX ``word/document.xml`` string.

    Returns descriptors such as::

        {"name": "服务明细", "kind": "table",
         "columns": ["服务内容", "数量"], "source": "docx_table"}

    Column names come from explicit ``{{列:...}}`` markers first. Any other
    plain placeholder in the marker row is also treated as a column unless it
    is a known system variable (those are filled globally, not per row).
    """
    fields = []
    seen = set()
    for table in TABLE_RE.findall(xml or ""):
        for row in ROW_RE.findall(table):
            text = _visible_text(row)
            marker = TABLE_MARKER_RE.search(text)
            if marker is None:
                continue
            name = _clean(marker.group(1))
            if not name or name in seen:
                continue

            columns = []
            for match in COLUMN_MARKER_RE.finditer(text):
                column_name = _clean(match.group(1))
                if column_name and column_name not in columns:
                    columns.append(column_name)
            # Strip table/column markers before looking for plain column names
            # so marker text itself is never offered as a column.
            remainder = COLUMN_MARKER_RE.sub("", TABLE_MARKER_RE.sub("", text))
            for match in PLACEHOLDER_RE.finditer(remainder):
                column_name = _clean(match.group(1))
                if (column_name and column_name not in columns
                        and not is_system(column_name)):
                    columns.append(column_name)

            fields.append({
                "name": name,
                "kind": "table",
                "columns": columns,
                "source": "docx_table",
            })
            seen.add(name)
    return fields


def expand_docx_tables(xml, values):
    """Replace marker rows with one OOXML row per supplied data record."""
    if not xml:
        return xml
    values = values or {}

    def render_row(row_xml, name):
        data = values.get(name)
        if not isinstance(data, list) or not data:
            data = [{}]
        rendered = []
        for record in data:
            if not isinstance(record, dict):
                record = {}
            rendered.append(_map_text_nodes(
                row_xml, lambda text, rec=record: _fill_markers(text, rec, values)
            ))
        return "".join(rendered)

    def expand_table(match):
        table_xml = match.group(0)

        def expand_row(row_match):
            row_xml = row_match.group(0)
            marker = TABLE_MARKER_RE.search(_visible_text(row_xml))
            if marker is None:
                return row_xml
            return render_row(row_xml, _clean(marker.group(1)))

        return ROW_RE.sub(expand_row, table_xml)

    return TABLE_RE.sub(expand_table, xml)


def expand_table_blocks(blocks, values):
    """Expand marker rows in parsed blocks (used by the built-in PDF writer).

    ``parse_blocks`` keeps a table as ``{"rows": [[cell, ...], ...]}``. This
    helper mirrors :func:`expand_docx_tables` for that normalised form so the
    no-WPS fallback still prints dynamic rows.
    """
    values = values or {}
    expanded = []
    for block in blocks or []:
        if block.get("type") != "table":
            expanded.append(block)
            continue
        rows = []
        for row in block.get("rows") or []:
            marker = None
            for cell in row:
                found = TABLE_MARKER_RE.search(cell.get("text") or "")
                if found is not None:
                    marker = found
                    break
            if marker is None:
                rows.append(row)
                continue

            name = _clean(marker.group(1))
            data = values.get(name)
            if not isinstance(data, list) or not data:
                data = [{}]
            for record in data:
                if not isinstance(record, dict):
                    record = {}
                rows.append([
                    {**cell, "text": _fill_markers(cell.get("text") or "", record, values)}
                    for cell in row
                ])
        expanded.append({**block, "rows": rows})
    return expanded


def table_value_complete(value):
    """True when a table field has at least one meaningful data row."""
    if not isinstance(value, list) or not value:
        return False
    for record in value:
        if not isinstance(record, dict):
            continue
        if any(_clean(item) for item in record.values()):
            return True
    return False
