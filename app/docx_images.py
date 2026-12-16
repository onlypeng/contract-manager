"""Extract inline images from a DOCX for the embedded PDF renderer.

Real language-engine paths (LibreOffice / WPS / Word / Gotenberg) print images
themselves. This module only serves the built-in fallback: it pulls
``word/media/*`` referenced by ``a:blip`` in ``word/document.xml`` so a
contract template with a logo or seal is not silently blanked out.

Floating/anchored shapes and image effects are out of scope — only inline
images with a resolvable relationship and a ``wp:extent`` are returned.
"""
import io
import xml.etree.ElementTree as ET
import zipfile

from .template_fields import W

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

EMU_PER_POINT = 12700.0
DOCUMENT_PART = "word/document.xml"
RELS_PART = "word/_rels/document.xml.rels"


def _relationships(archive):
    """Map relationship id -> archive member path."""
    mapping = {}
    if RELS_PART not in archive.namelist():
        return mapping
    try:
        root = ET.fromstring(archive.read(RELS_PART))
    except (ET.ParseError, KeyError):
        return mapping
    for node in root.findall(PKG_REL + "Relationship"):
        rid = node.get("Id")
        target = node.get("Target")
        if not rid or not target:
            continue
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = "word/" + target.lstrip("./")
        mapping[rid] = path
    return mapping


def extract_images(docx_bytes):
    """Return ``{rId: {"bytes", "width", "height"}}`` for inline images.

    ``width``/``height`` are in PDF points from ``wp:extent``. Missing or
    corrupt media is skipped so a bad image never aborts document rendering.
    """
    result = {}
    if not docx_bytes:
        return result
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
            names = set(archive.namelist())
            if DOCUMENT_PART not in names:
                return result
            rels = _relationships(archive)
            try:
                root = ET.fromstring(archive.read(DOCUMENT_PART))
            except ET.ParseError:
                return result
            for drawing in root.iter(W + "drawing"):
                blip = drawing.find(".//" + A + "blip")
                if blip is None:
                    continue
                rid = blip.get(R + "embed")
                path = rels.get(rid) if rid else None
                if not path or path not in names:
                    continue
                extent = drawing.find(".//" + WP + "extent")
                width = height = 0.0
                if extent is not None:
                    try:
                        width = float(extent.get("cx", 0)) / EMU_PER_POINT
                        height = float(extent.get("cy", 0)) / EMU_PER_POINT
                    except (TypeError, ValueError):
                        width = height = 0.0
                try:
                    result[rid] = {
                        "bytes": archive.read(path),
                        "width": width,
                        "height": height,
                    }
                except (KeyError, OSError):
                    continue
    except (zipfile.BadZipFile, OSError):
        pass
    return result


def image_id_for_block(paragraph):
    """Return the relationship id of an inline image in ``paragraph``, or None."""
    for drawing in paragraph.iter(W + "drawing"):
        blip = drawing.find(".//" + A + "blip")
        if blip is not None:
            rid = blip.get(R + "embed")
            if rid:
                return rid
    return None
