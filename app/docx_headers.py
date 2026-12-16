"""Extract header/footer text from a DOCX for the embedded PDF renderer.

Word stores headers/footers in ``word/headerN.xml`` / ``word/footerN.xml``.
For built-in rendering we only need the plain text (and its alignment), which
is stamped on every page. Real layout engines already handle headers natively.
"""
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from .template_fields import W

HEADER_RE = re.compile(r"word/header\d*\.xml$")
FOOTER_RE = re.compile(r"word/footer\d*\.xml$")


def _text_and_align(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return "", "left"
    parts = []
    align = "left"
    for para in root.iter(W + "p"):
        ppr = para.find(W + "pPr")
        if ppr is not None:
            jc = ppr.find(W + "jc")
            if jc is not None:
                value = jc.get(W + "val")
                if value in ("center", "right", "end"):
                    align = "center" if value == "center" else "right"
        for node in para.iter():
            if node.tag == W + "t":
                parts.append(node.text or "")
        parts.append("\n")
    return "".join(parts).strip(), align


def extract_headers(docx_bytes):
    """Return ``{"header", "footer", "header_align", "footer_align"}``.

    Missing or unreadable parts yield empty strings. Only the first part of
    each kind is used — enough for the common single-section contract.
    """
    result = {
        "header": "", "footer": "",
        "header_align": "left", "footer_align": "center",
    }
    if not docx_bytes:
        return result
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
            for name in sorted(archive.namelist()):
                try:
                    xml = archive.read(name).decode("utf-8")
                except (KeyError, UnicodeDecodeError):
                    continue
                if HEADER_RE.search(name) and not result["header"]:
                    text, align = _text_and_align(xml)
                    if text:
                        result["header"], result["header_align"] = text, align
                elif FOOTER_RE.search(name) and not result["footer"]:
                    text, align = _text_and_align(xml)
                    if text:
                        result["footer"], result["footer_align"] = text, align
    except (zipfile.BadZipFile, OSError):
        pass
    return result
