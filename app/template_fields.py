"""Placeholder discovery and value filling for contract templates.

Templates mark fillable spots with ``{{字段名}}``. This module parses DOCX,
DOC and PDF templates into a common list of paragraph dictionaries, discovers
the ``{{字段}}`` markers, renders a print-ready HTML preview with the entered
values filled in, and can emit a filled DOCX file for download.

DOCX templates additionally support repeating table rows via
``{{表格:表格名}}`` + ``{{列:列名}}``; :mod:`app.table_fields` expands the
prototype row before this module fills the remaining scalar markers.

DOC/DOCX/PDF all go through the same paragraph representation; DOCX keeps its
native formatting on download, while DOC/PDF are rebuilt into a clean DOCX.
Uses pypdf/olefile for the legacy formats and the standard library otherwise.
"""
import html as html_lib
import io
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape as xml_escape, unescape as xml_unescape

# Field names allow Chinese, letters, digits, spaces and common punctuation,
# but never braces so nested/adjacent markers cannot be mis-parsed.
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]{1,120}?)\s*\}\}")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DOCUMENT_PART = "word/document.xml"

# Tokens inside a paragraph that carry visible text.
TOKEN_RE = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>|<w:br\s*/?>", re.S)
PARA_RE = re.compile(r"(<w:p(?:\s[^>]*)?>)(.*?)(</w:p>)", re.S)
RPR_RE = re.compile(r"<w:rPr>.*?</w:rPr>", re.S)
PPR_RE = re.compile(r"<w:pPr>.*?</w:pPr>", re.S)

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{title} · 打印预览</title>
<style>
@page {{ size: A4; margin: 18mm 16mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; padding: 26px 30px 70px; font-family: "SimSun", "宋体",
  "Microsoft YaHei", serif; font-size: 12pt; line-height: 1.75; color: #1a1a1a;
  background: #eef1f6; }}
.doc {{ max-width: 210mm; min-height: 297mm; margin: 0 auto; background: #fff;
  padding: 20mm 18mm; box-shadow: 0 6px 24px rgba(0,0,0,.12); }}
p {{ margin: 0 0 8pt; }}
.hint {{ color: #94a3b8; font-size: 10.5pt; }}
.toolbar {{ position: fixed; right: 24px; bottom: 24px; display: flex; gap: 10px; }}
.toolbar button {{ padding: 10px 18px; border: 0; border-radius: 8px;
  background: #4f46e5; color: #fff; font-size: 14px; cursor: pointer;
  box-shadow: 0 4px 14px rgba(79,70,229,.35); }}
.toolbar button.secondary {{ background: #fff; color: #4f46e5;
  border: 1px solid #c7d2fe; box-shadow: none; }}
@media print {{
  body {{ background: #fff; padding: 0; }}
  .doc {{ box-shadow: none; padding: 0; max-width: none; min-height: 0; }}
  .toolbar {{ display: none; }}
}}
</style></head><body>
<div class="doc">{body}</div>
<div class="toolbar">
  <button class="secondary" onclick="window.close()">关闭</button>
  <button onclick="window.print()">打印合同</button>
</div>
</body></html>"""

# Minimal DOCX package used when rebuilding a filled document from PDF/DOC text.
_DOCX_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
_DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    "</Relationships>"
)


def read_document_xml(docx_bytes):
    """Return word/document.xml text from DOCX bytes, or None if invalid."""
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
            names = archive.namelist()
            if DOCUMENT_PART not in names:
                return None
            return archive.read(DOCUMENT_PART).decode("utf-8")
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError, KeyError):
        return None


# ---------------------------------------------------------------------------
# Paragraph extraction — one normalised representation for every format.
# Each paragraph: {"text", "align", "bold", "size", "color"}
# ---------------------------------------------------------------------------
def _para(text, align=None, bold=False, size=None, color=None):
    return {"text": text, "align": align, "bold": bold, "size": size, "color": color}


def parse_docx_paragraphs(xml):
    """Parse DOCX document.xml into normalised paragraphs."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    paragraphs = []
    for element in root.iter(W + "p"):
        parts = []
        for node in element.iter():
            if node.tag == W + "t":
                parts.append(node.text or "")
            elif node.tag == W + "br":
                parts.append("\n")
            elif node.tag == W + "tab":
                parts.append("\t")
        text = "".join(parts)
        jc = element.find(f"{W}pPr/{W}jc")
        align = jc.get(W + "val") if jc is not None else None
        rpr = element.find(f".//{W}rPr")
        bold = bool(rpr is not None and (
            rpr.find(W + "b") is not None or rpr.find(W + "bCs") is not None))
        size = None
        color = None
        if rpr is not None:
            sz = rpr.find(W + "sz")
            if sz is not None and sz.get(W + "val"):
                try:
                    size = int(sz.get(W + "val")) / 2
                except (TypeError, ValueError):
                    pass
            clr = rpr.find(W + "color")
            if clr is not None and clr.get(W + "val"):
                color = clr.get(W + "val")
        paragraphs.append(_para(text, align, bold, size, color))
    return paragraphs


def _acro_field_kind(field):
    """Infer a widget kind from an AcroForm field's /FT and name."""
    try:
        field_type = str(field.get("/FT", "") or "")
    except Exception:
        field_type = ""
    if field_type == "/Btn":
        # Check boxes / radios are filled with a short value too.
        return "text"
    if field_type == "/Ch":
        return "select"
    try:
        name = str(field.get("/T", "") or "")
    except Exception:
        name = ""
    return infer_kind(name)


def extract_acroform_fields(data):
    """Return AcroForm widget fields found in a PDF as template fields.

    Only fillable widgets (/Tx text, /Ch choice, /Btn check/radio) are
    returned; signature fields and unnamed widgets are ignored. Values are
    keyed by the widget's field name (/T), which is stable even when multiple
    widgets share a name (e.g. a radio group).
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        return []
    try:
        reader = PdfReader(io.BytesIO(data))
        fields = reader.get_fields() or {}
    except Exception:
        return []
    result = []
    seen = set()
    for name, field in fields.items():
        name = str(name or "").strip()
        if not name or name in seen:
            continue
        try:
            field_type = str(field.get("/FT", "") or "")
        except Exception:
            field_type = ""
        if field_type == "/Sig":  # digital signature widgets are not fillable text
            continue
        seen.add(name)
        item = {"name": name, "kind": _acro_field_kind(field), "source": "acroform"}
        options = []
        if item["kind"] == "select":
            try:
                raw_options = field.get("/Opt") or []
            except Exception:
                raw_options = []
            for option in raw_options:
                if isinstance(option, (list, tuple)) and option:
                    option = option[0]
                if option is not None:
                    text = str(option).strip()
                    if text and text not in options:
                        options.append(text)
            item["options"] = options
        result.append(item)
    return result


def parse_pdf_paragraphs(data):
    """Extract text lines and AcroForm widgets from a PDF with pypdf."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("缺少 pypdf 依赖，无法解析 PDF 模板。") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        lines = []
        for page in reader.pages:
            text = page.extract_text() or ""
            lines.extend(text.splitlines())
        paragraphs = [_para(line) for line in lines]
        # Surface fillable form widgets as virtual placeholders so the shared
        # field-discovery / render pipeline can treat them like {{字段}}.
        # This keeps printing/downloading on the existing path (no in-place
        # PDF editing); filled values appear in the HTML preview and rebuilt
        # DOCX under a clearly labelled section.
        acro_fields = extract_acroform_fields(data)
        if acro_fields:
            paragraphs.append(_para("表单填写内容", bold=True))
            for field in acro_fields:
                paragraphs.append(_para(
                    f"{field['name']}：{{{{{field['name']}}}}}"
                ))
        return paragraphs
    except Exception as exc:  # pypdf raises several custom exception types
        raise ValueError(f"PDF 解析失败：{exc}") from exc


def _doc_text(data):
    """Extract the main text stream from a Word 97-2003 .doc via olefile."""
    try:
        import olefile
    except ImportError as exc:
        raise ValueError("缺少 olefile 依赖，无法解析 DOC 模板。") from exc
    try:
        ole = olefile.OleFileIO(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"DOC 文件无法打开：{exc}") from exc
    try:
        word = ole.openstream("WordDocument").read()
        if len(word) < 0x1C:
            raise ValueError("DOC 文件结构异常。")
        flags = int.from_bytes(word[0x0A:0x0C], "little")
        table_name = "1Table" if flags & 0x0200 else "0Table"
        if not ole.exists(table_name):
            table_name = "0Table" if ole.exists("0Table") else "1Table"
        table = ole.openstream(table_name).read()
        fc_clx = int.from_bytes(word[0x1A2:0x1A6], "little")
        lcb_clx = int.from_bytes(word[0x1A6:0x1AA], "little")
        clx = table[fc_clx:fc_clx + lcb_clx]

        # Locate the Pcdt table inside the CLX.
        pos = 0
        pcdt = None
        while pos < len(clx):
            kind = clx[pos]
            if kind == 0x01:  # Prc — skip
                if pos + 3 > len(clx):
                    break
                skip = int.from_bytes(clx[pos + 1:pos + 3], "little")
                pos += 3 + skip
            elif kind == 0x02:  # Pcdt
                length = int.from_bytes(clx[pos + 1:pos + 5], "little")
                pcdt = clx[pos + 5:pos + 5 + length]
                break
            else:
                break
        if not pcdt:
            raise ValueError("DOC 文件缺少文本索引表。")

        count = (len(pcdt) - 4) // 12
        cps = [int.from_bytes(pcdt[i * 4:i * 4 + 4], "little") for i in range(count + 1)]
        pcd_start = (count + 1) * 4
        chunks = []
        for i in range(count):
            fc_raw = int.from_bytes(
                pcdt[pcd_start + i * 8 + 2:pcd_start + i * 8 + 6], "little")
            compressed = bool(fc_raw & 0x40000000)
            fc = fc_raw & 0x3FFFFFFF
            if compressed:
                fc //= 2
            length = cps[i + 1] - cps[i]
            if length <= 0:
                continue
            if compressed:
                raw = word[fc:fc + length]
                try:
                    chunks.append(raw.decode("gb18030"))
                except UnicodeDecodeError:
                    chunks.append(raw.decode("cp1252", "replace"))
            else:
                raw = word[fc:fc + length * 2]
                chunks.append(raw.decode("utf-16le", "replace"))
        return "".join(chunks)
    finally:
        ole.close()


def parse_doc_paragraphs(data):
    """Split legacy DOC text into normalised paragraphs."""
    text = _doc_text(data)
    lines = text.replace("\r", "\n").split("\n")
    return [_para(line) for line in lines]


def parse_document(data, ext):
    """Parse template bytes into normalised paragraphs for any supported ext."""
    ext = (ext or "").lower().lstrip(".")
    if ext == "docx":
        xml = read_document_xml(data)
        if xml is None:
            raise ValueError("无法读取 DOCX 模板内容。")
        return parse_docx_paragraphs(xml)
    if ext == "pdf":
        return parse_pdf_paragraphs(data)
    if ext == "doc":
        return parse_doc_paragraphs(data)
    raise ValueError("不支持的模板格式。")


# ---------------------------------------------------------------------------
# Field discovery and rendering (shared by all formats)
# ---------------------------------------------------------------------------
def infer_kind(name):
    """Suggest an input widget from the field label."""
    if "日期" in name or "时间" in name or name.endswith("日"):
        return "date"
    if any(key in name for key in ("金额", "价款", "费用", "价格", "数量", "份数", "天数")):
        return "number"
    if any(key in name for key in ("内容", "标准", "描述", "说明", "备注", "条款", "范围", "方式")):
        return "textarea"
    return "text"


def extract_fields_from_paragraphs(paragraphs):
    """Return ordered, de-duplicated ``{{字段}}`` markers as name/kind pairs."""
    fields = []
    seen = set()
    for paragraph in paragraphs:
        for match in PLACEHOLDER_RE.finditer(paragraph.get("text", "")):
            name = match.group(1).strip()
            if name and name not in seen:
                seen.add(name)
                fields.append({"name": name, "kind": infer_kind(name)})
    return fields


def extract_fields(docx_bytes):
    """Backward-compatible helper: discover fields directly from DOCX bytes."""
    xml = read_document_xml(docx_bytes)
    if not xml:
        return []
    return extract_fields_from_paragraphs(parse_docx_paragraphs(xml))


def _replacement(match, values):
    """Replace one marker with its value; keep the marker if value is absent."""
    name = match.group(1).strip()
    value = values.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        return match.group(0)
    return str(value)


def fill_paragraphs(paragraphs, values):
    """Return copies of paragraphs with ``{{字段}}`` markers replaced.

    Markers without a value are kept, matching the preview/DOCX behaviour.
    """
    filled = []
    for paragraph in paragraphs:
        item = dict(paragraph)
        item["text"] = PLACEHOLDER_RE.sub(
            lambda match: _replacement(match, values), paragraph.get("text", "")
        )
        filled.append(item)
    return filled


def _paragraph_style(paragraph):
    """Translate paragraph properties into inline CSS."""
    styles = []
    align = paragraph.get("align")
    align_map = {
        "center": "center", "left": "left", "right": "right",
        "both": "justify", "distribute": "justify",
    }
    if align in align_map:
        styles.append("text-align:" + align_map[align])
    if paragraph.get("bold"):
        styles.append("font-weight:700")
    size = paragraph.get("size")
    if size and 6 <= size <= 72:
        styles.append(f"font-size:{size:g}pt")
    if paragraph.get("color"):
        styles.append("color:#" + paragraph["color"])
    return ";".join(styles)


def build_preview_html(paragraphs, values, title="合同"):
    """Build print-ready HTML from normalised paragraphs with values filled."""
    output = []
    for paragraph in paragraphs:
        text = paragraph.get("text", "")
        filled = PLACEHOLDER_RE.sub(lambda m: _replacement(m, values), text)
        if not filled.strip():
            output.append('<p class="hint" style="min-height:1.2em"><br/></p>')
            continue
        safe = html_lib.escape(filled).replace("\n", "<br/>")
        style = _paragraph_style(paragraph)
        attr = f' style="{style}"' if style else ""
        output.append(f"<p{attr}>{safe}</p>")
    return HTML_TEMPLATE.format(
        title=html_lib.escape(title or "合同"),
        body="\n".join(output),
    )


def render_preview_html(docx_bytes, values, title="合同"):
    """Backward-compatible helper: print-ready HTML from DOCX bytes."""
    xml = read_document_xml(docx_bytes)
    if xml is None:
        raise ValueError("无法读取模板文件内容。")
    return build_preview_html(parse_docx_paragraphs(xml), values, title)


def build_filled_docx(paragraphs, values):
    """Build a clean DOCX from normalised paragraphs with values filled."""
    body = []
    for paragraph in paragraphs:
        filled = PLACEHOLDER_RE.sub(
            lambda m: _replacement(m, values), paragraph.get("text", "")
        )
        align = paragraph.get("align")
        ppr = ""
        if align in ("center", "left", "right", "both"):
            ppr = f'<w:pPr><w:jc w:val="{align}"/></w:pPr>'
        rpr_parts = []
        if paragraph.get("bold"):
            rpr_parts.append("<w:b/>")
        if paragraph.get("size"):
            val = int(round(paragraph["size"] * 2))
            rpr_parts.append(f'<w:sz w:val="{val}"/><w:szCs w:val="{val}"/>')
        if paragraph.get("color"):
            rpr_parts.append(f'<w:color w:val="{paragraph["color"]}"/>')
        rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>" if rpr_parts else ""
        runs = []
        for index, line in enumerate(filled.split("\n")):
            if index:
                runs.append("<w:r><w:br/></w:r>")
            runs.append(
                f'<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(line)}</w:t></w:r>'
            )
        body.append(f"<w:p>{ppr}{''.join(runs)}</w:p>")
    section = (
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body)}{section}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _DOCX_TYPES)
        archive.writestr("_rels/.rels", _DOCX_RELS)
        archive.writestr(DOCUMENT_PART, document)
    return buffer.getvalue()


def render_filled_docx(docx_bytes, values):
    """Return DOCX bytes with placeholders replaced (keeps native DOCX layout)."""
    xml = read_document_xml(docx_bytes)
    if xml is None:
        raise ValueError("无法读取模板文件内容。")

    # Grow ``{{表格:...}}`` prototype rows before the paragraph pass so each
    # generated row keeps its original cell layout and run formatting.
    from .table_fields import expand_docx_tables

    xml = expand_docx_tables(xml, values or {})

    def fill_paragraph(match):
        open_tag, inner, close_tag = match.group(1), match.group(2), match.group(3)
        text = _text_from_paragraph_xml(inner)
        if not PLACEHOLDER_RE.search(text):
            return match.group(0)
        filled = PLACEHOLDER_RE.sub(lambda m: _replacement(m, values), text)
        rpr_match = RPR_RE.search(inner)
        rpr = rpr_match.group(0) if rpr_match else ""
        ppr_match = PPR_RE.search(inner)
        runs = []
        for index, line in enumerate(filled.split("\n")):
            if index:
                runs.append("<w:r><w:br/></w:r>")
            runs.append(
                f'<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(line)}</w:t></w:r>'
            )
        new_inner = (ppr_match.group(0) if ppr_match else "") + "".join(runs)
        return open_tag + new_inner + close_tag

    new_xml = PARA_RE.sub(fill_paragraph, xml)
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as source, zipfile.ZipFile(
        buffer, "w", zipfile.ZIP_DEFLATED
    ) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == DOCUMENT_PART:
                data = new_xml.encode("utf-8")
            target.writestr(item, data)
    return buffer.getvalue()


def _text_from_paragraph_xml(paragraph_xml):
    parts = []
    for match in TOKEN_RE.finditer(paragraph_xml):
        if match.group(1) is not None:
            parts.append(xml_unescape(match.group(1)))
        else:
            parts.append("\n")
    return "".join(parts)
