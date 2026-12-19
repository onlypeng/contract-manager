"""Server-side preview renderers for uploaded office documents.

PDFs and images are served inline as-is; the formats below cannot be rendered
by the browser natively, so we convert their content into a simple, fully
escaped HTML page that opens in a new tab.  Preview is read-only and never
modifies the stored file.
"""
from __future__ import annotations

import html
import zipfile
from datetime import date, datetime
from xml.etree import ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

MAX_TABLE_ROWS = 200
MAX_TABLE_COLS = 40
MAX_SLIDES = 60


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _wrap_html(title: str, body: str, note: str = "") -> str:
    safe_title = html.escape(title or "文件预览")
    note_html = (
        f'<span class="preview-note">{html.escape(note)}</span>' if note else ""
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; padding: 0 0 40px; background: #f3f5f9; color: #1f2937;
         font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", Arial, sans-serif;
         font-size: 14px; line-height: 1.7; }}
  .preview-bar {{ position: sticky; top: 0; z-index: 2; display: flex; flex-wrap: wrap;
                  gap: 10px; align-items: center; padding: 10px 24px;
                  background: #ffffff; border-bottom: 1px solid #e5eaf2;
                  font-weight: 650; }}
  .preview-note {{ color: #6b7280; font-weight: 400; font-size: 12.5px; }}
  .preview-body {{ max-width: 1000px; margin: 20px auto; padding: 28px 32px;
                   background: #ffffff; border: 1px solid #e5eaf2;
                   border-radius: 12px; box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04); }}
  h1, h2, h3, h4 {{ margin: 18px 0 10px; line-height: 1.4; color: #111827; }}
  h1 {{ font-size: 22px; }} h2 {{ font-size: 19px; }} h3 {{ font-size: 16px; }}
  p {{ margin: 8px 0; }} .spacer {{ height: 10px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 12px 0 18px; font-size: 13px; }}
  th, td {{ border: 1px solid #d7deea; padding: 7px 10px; text-align: left;
            vertical-align: top; word-break: break-word; }}
  th {{ background: #f5f7fb; font-weight: 650; }}
  .sheet-title {{ margin: 22px 0 8px; padding: 8px 12px; background: #eef2ff;
                  border-radius: 8px; font-weight: 650; color: #3730a3; }}
  .slide {{ margin: 0 0 20px; padding: 18px 20px; border: 1px solid #e5eaf2;
            border-radius: 10px; }}
  .slide-title {{ font-size: 12px; font-weight: 700; color: #4f46e5;
                  text-transform: uppercase; letter-spacing: .04em; margin-bottom: 10px; }}
  .empty {{ color: #6b7280; }}
</style>
</head>
<body>
<div class="preview-bar">{safe_title}{note_html}</div>
<div class="preview-body">{body}</div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------
def _docx_para_text(paragraph) -> tuple[str, str]:
    parts = []
    for node in paragraph.iter():
        tag = _local(node.tag)
        if tag == "t":
            parts.append(node.text or "")
        elif tag == "tab":
            parts.append("\t")
        elif tag in ("br", "cr"):
            parts.append("\n")
    style = ""
    ppr = paragraph.find(_q(W_NS, "pPr"))
    if ppr is not None:
        pstyle = ppr.find(_q(W_NS, "pStyle"))
        if pstyle is not None:
            style = (pstyle.get(_q(W_NS, "val")) or "").lower()
    return "".join(parts), style


def _docx_paragraph_html(paragraph) -> str:
    text, style = _docx_para_text(paragraph)
    if not text.strip():
        return '<div class="spacer"></div>'
    escaped = html.escape(text).replace("\n", "<br>").replace("\t", "&emsp;")
    if style.startswith("title") or style == "heading1" or style.startswith("heading 1"):
        return f"<h1>{escaped}</h1>"
    if style.startswith("heading2"):
        return f"<h2>{escaped}</h2>"
    if style.startswith("heading3") or style.startswith("heading4"):
        return f"<h3>{escaped}</h3>"
    if style.startswith("heading"):
        return f"<h3>{escaped}</h3>"
    return f"<p>{escaped}</p>"


def _docx_table_html(table) -> str:
    rows_html = []
    row_count = 0
    for tr in table.findall(_q(W_NS, "tr")):
        if row_count >= MAX_TABLE_ROWS:
            break
        row_count += 1
        cells_html = []
        cell_count = 0
        for tc in tr.findall(_q(W_NS, "tc")):
            if cell_count >= MAX_TABLE_COLS:
                break
            cell_count += 1
            paragraphs = []
            for p in tc.findall(_q(W_NS, "p")):
                text, _style = _docx_para_text(p)
                if text.strip():
                    paragraphs.append(html.escape(text).replace("\n", "<br>"))
            cells_html.append(f"<td>{'<br>'.join(paragraphs) or '&nbsp;'}</td>")
        rows_html.append(f"<tr>{''.join(cells_html)}</tr>")
    if not rows_html:
        return ""
    return f"<table>{''.join(rows_html)}</table>"


def render_docx_html(path: str, title: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            if "word/document.xml" not in archive.namelist():
                return None
            root = ET.fromstring(archive.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError):
        return None
    body_el = root.find(_q(W_NS, "body"))
    if body_el is None:
        return None
    chunks = []
    drawn = False
    for child in body_el:
        tag = _local(child.tag)
        if tag == "p":
            if any(_local(n.tag) == "drawing" for n in child.iter()):
                drawn = True
            chunks.append(_docx_paragraph_html(child))
        elif tag == "tbl":
            chunks.append(_docx_table_html(child))
    note = "在线预览（由 DOCX 内容转换，仅展示文字与表格，排版可能略有差异）"
    if drawn:
        note += "；文档包含图片/图形对象，未在预览中显示"
    return _wrap_html(title, "".join(chunks) or '<p class="empty">文档没有可预览的文字内容</p>', note)


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------
def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    return str(value)


def render_xlsx_html(path: str, title: str) -> str | None:
    try:
        import openpyxl

        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return None
    chunks = []
    truncated = False
    try:
        for sheet in workbook.worksheets:
            chunks.append(f'<div class="sheet-title">{html.escape(sheet.title)}</div>')
            rows_html = []
            row_count = 0
            for row in sheet.iter_rows(values_only=True):
                if row_count >= MAX_TABLE_ROWS:
                    truncated = True
                    break
                row_count += 1
                values = list(row)
                if any(v not in (None, "") for v in values):
                    cells = [
                        f"<td>{html.escape(_cell_text(v))}</td>"
                        for v in values[:MAX_TABLE_COLS]
                    ]
                    rows_html.append(f"<tr>{''.join(cells)}</tr>")
                if len(values) > MAX_TABLE_COLS:
                    truncated = True
            if rows_html:
                chunks.append(f"<table>{''.join(rows_html)}</table>")
            else:
                chunks.append('<p class="empty">（空工作表）</p>')
    finally:
        try:
            workbook.close()
        except Exception:
            pass
    note = "在线预览（由 XLSX 内容转换，仅展示单元格文本，不含公式与样式）"
    if truncated:
        note += f"；内容较多，仅显示每个工作表前 {MAX_TABLE_ROWS} 行 / {MAX_TABLE_COLS} 列"
    return _wrap_html(
        title,
        "".join(chunks) or '<p class="empty">工作簿没有可预览的内容</p>',
        note,
    )


# ---------------------------------------------------------------------------
# PPTX
# ---------------------------------------------------------------------------
def render_pptx_html(path: str, title: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            names = [
                name for name in archive.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            ]
            if not names:
                return None

            def slide_no(name: str) -> int:
                tail = name.rsplit("slide", 1)[-1].split(".", 1)[0]
                return int(tail) if tail.isdigit() else 0

            names.sort(key=slide_no)
            chunks = []
            for index, name in enumerate(names[:MAX_SLIDES], start=1):
                try:
                    root = ET.fromstring(archive.read(name))
                except ET.ParseError:
                    continue
                paragraphs = []
                for p in root.iter(_q(A_NS, "p")):
                    texts = [
                        (t.text or "")
                        for t in p.iter(_q(A_NS, "t"))
                    ]
                    text = "".join(texts).strip()
                    if text:
                        paragraphs.append(html.escape(text))
                body = "".join(
                    f"<p>{line}</p>" for line in paragraphs
                ) or '<p class="empty">（本页没有文字内容）</p>'
                chunks.append(
                    f'<div class="slide"><div class="slide-title">幻灯片 {index}</div>{body}</div>'
                )
    except (zipfile.BadZipFile, KeyError, OSError):
        return None
    note = "在线预览（由 PPTX 内容转换，仅展示每页文字，不含图片与版式）"
    if len(names) > MAX_SLIDES:
        note += f"；仅显示前 {MAX_SLIDES} 页"
    return _wrap_html(title, "".join(chunks), note)


OFFICE_RENDERERS = {
    "docx": render_docx_html,
    "xlsx": render_xlsx_html,
    "pptx": render_pptx_html,
}
