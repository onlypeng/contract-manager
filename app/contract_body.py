"""Generate a contract body PDF from its template and archive it.

When a contract is created from a fillable template, its body is rendered to a
clean A4 PDF and stored as a ``draft`` file, so the contract carries the actual
document instead of only a reference to the template.

Archiving is best-effort: any failure must never block contract creation.
"""
import os

from flask import current_app

from .db import get_db
from .docx_blocks import fill_blocks, parse_blocks
from .docx_to_pdf import convert_docx
from .pdf_render import build_contract_pdf, build_contract_pdf_from_paragraphs
from . import pdf_render_embedded
from .template_fields import (
    fill_paragraphs, parse_document, read_document_xml, render_filled_docx,
)
from .utils import file_sha256, make_stored_path, now_str, safe_upload_path

PDF_MIME = "application/pdf"


def _render_pdf(blocks=None, paragraphs=None, title=None, images=None,
                headers=None):
    """Render with an embedded CJK font when available, else the legacy writer.

    The embedded path embeds a real host font (SimSun / YaHei / Noto CJK) so
    ASCII stays proportional and the output matches Word. The legacy path uses
    non-embedded CID fonts that substitute as full width; it remains as a
    graceful fallback for minimal installations without PyMuPDF or a CJK font.
    """
    if paragraphs is not None:
        embedded = pdf_render_embedded.build_contract_pdf_from_paragraphs
        legacy = build_contract_pdf_from_paragraphs
        payload = paragraphs
    else:
        embedded = pdf_render_embedded.build_contract_pdf
        legacy = build_contract_pdf
        payload = blocks
    if pdf_render_embedded.available():
        try:
            if paragraphs is None:
                return embedded(payload, title=title, images=images,
                                headers=headers)
            return embedded(payload, title=title)
        except Exception:
            pass
    return legacy(payload, title=title)


def _store_pdf(contract_id, user_id, data, filename, remark=None):
    """Write PDF bytes under the uploads folder and register a draft file row."""
    db = get_db()
    relative = make_stored_path(contract_id, filename)
    absolute = safe_upload_path(relative)
    if absolute is None:
        raise ValueError("无效的存储路径。")
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    with open(absolute, "wb") as handle:
        handle.write(data)

    version_row = db.execute(
        """SELECT MAX(version_no) AS max_version FROM contract_file
            WHERE contract_id = ? AND file_category = 'draft'
              AND COALESCE(file_type, '') = COALESCE(?, '')""",
        (contract_id, "main"),
    ).fetchone()
    version_no = (version_row["max_version"] or 0) + 1

    # Only one draft body stays current; earlier versions remain as history.
    db.execute(
        """UPDATE contract_file SET is_current = 0
            WHERE contract_id = ? AND file_category = 'draft'
              AND COALESCE(file_type, '') = COALESCE(?, '')
              AND deleted_at IS NULL""",
        (contract_id, "main"),
    )
    cursor = db.execute(
        """INSERT INTO contract_file
             (contract_id, file_category, file_type, original_name, stored_path,
              file_size, mime_type, file_hash, version_no, is_current, remark,
              uploaded_by, uploaded_at)
           VALUES (?, 'draft', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
        (
            contract_id, "main", filename, relative.replace("\\", "/"),
            len(data), PDF_MIME, file_sha256(absolute), version_no, remark,
            user_id, now_str(),
        ),
    )
    db.commit()
    return cursor.lastrowid


def generate_body_pdf(template, values, title=None, seal=False):
    """Render a template plus values into PDF bytes; ``None`` when impossible.

    When ``seal`` is true the company's electronic seal (if configured) is
    stamped onto the signature area before the PDF is returned.
    """
    if not template or not template["stored_path"]:
        return None
    absolute = safe_upload_path(template["stored_path"])
    if absolute is None or not os.path.isfile(absolute):
        return None
    extension = template["stored_path"].rsplit(".", 1)[-1].lower()

    def finish(pdf):
        if not pdf or not seal:
            return pdf
        try:
            from .seal import stamp_company_seal

            return stamp_company_seal(pdf)
        except Exception:
            return pdf

    try:
        with open(absolute, "rb") as handle:
            data = handle.read()
        if extension == "docx":
            # Preferred path: fill the DOCX in place and let a real layout
            # engine (LibreOffice / WPS / Word) print it. This keeps images,
            # tables and every paragraph/run property intact.
            try:
                filled = render_filled_docx(data, values or {})
            except (ValueError, KeyError):
                filled = None
            if filled:
                converted = convert_docx(filled)
                if converted:
                    return finish(converted)
            # Fallback: built-in renderer keeps tables and paragraph formatting
            # so the document is still readable without any office engine.
            xml = read_document_xml(filled or data)
            if xml is None:
                return None
            blocks = fill_blocks(parse_blocks(xml), values or {})
            from .docx_images import extract_images
            from .docx_headers import extract_headers
            images = extract_images(filled or data)
            headers = extract_headers(filled or data)
            if not any(
                (block.get("text") or "").strip() or block.get("rows")
                or (block.get("image_id") and block["image_id"] in images)
                for block in blocks
            ):
                return None
            return finish(_render_pdf(blocks=blocks, title=title, images=images,
                                      headers=headers))
        paragraphs = fill_paragraphs(parse_document(data, extension), values or {})
        if not any((item.get("text") or "").strip() for item in paragraphs):
            return None
        return finish(_render_pdf(paragraphs=paragraphs, title=title))
    except (OSError, ValueError):
        return None


def archive_contract_body(contract_id, user_id, template, values, title=None,
                          seal=False):
    """Generate and store the body PDF; silently returns ``None`` on failure.

    ``values`` is expected to already contain the resolved fixed variables.
    """
    data = generate_body_pdf(template, values, title, seal=seal)
    if not data:
        return None
    safe_title = (title or "合同正文").replace("/", "-").replace("\\", "-")
    try:
        return _store_pdf(
            contract_id, user_id, data, f"{safe_title}.pdf",
            remark="由模板自动生成",
        )
    except Exception:  # never block contract creation on archive failure
        return None


def freeze_contract_body(contract_id, user_id=None):
    """Mark the current body draft as the approved version.

    Called when an approval flow completes: the body that exists at that moment
    becomes version N (a fixed reference), while any later regeneration starts
    a new draft awaiting the next approval round.
    """
    db = get_db()
    row = db.execute(
        """SELECT id, version_no FROM contract_file
            WHERE contract_id = ? AND file_category = 'draft'
              AND COALESCE(file_type, '') = 'main'
              AND is_current = 1 AND deleted_at IS NULL AND frozen_at IS NULL
            ORDER BY version_no DESC LIMIT 1""",
        (contract_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        db.execute(
            "UPDATE contract_file SET frozen_at = ?, frozen_by = ? WHERE id = ?",
            (now_str(), user_id, row["id"]),
        )
        db.commit()
    except Exception:  # freezing must never break the approval result
        db.rollback()
        return None
    return {"file_id": row["id"], "version_no": row["version_no"]}


def load_template_row(template_id):
    """Fetch an active template row, or ``None``."""
    if not template_id:
        return None
    return get_db().execute(
        "SELECT * FROM contract_template WHERE id = ? AND is_active = 1",
        (template_id,),
    ).fetchone()
