"""Contract template uploads, editing, activation, downloads and filling.

Field sources are unified here: text ``{{字段}}`` markers, PDF AcroForm widgets
and DOCX repeating-table markers all appear in one ``/fields`` response so the
contract editor only has to render one list of controls.
"""
import io
import json
import os
import secrets

from flask import Response, current_app, request, send_file

from ..db import get_db
from ..file_names import clean_display_name
from ..master_links import (
    link_filter, load_tags, parse_links, save_tags, tag_map,
)
from ..permission_catalog import user_permission_keys
from ..permissions import can_edit_contract
from ..rate_limit import check_rate_limit
from ..sample_template import build_sample_docx
from ..sample_template_pdf import build_sample_pdf
from ..template_fields import (
    build_filled_docx,
    build_preview_html,
    extract_acroform_fields,
    extract_fields_from_paragraphs,
    parse_document,
    read_document_xml,
    render_filled_docx,
)
from ..table_fields import parse_table_fields
from ..company import read_company
from ..legacy_vars import normalize_file
from ..template_vars import (
    apply_system_values, contract_context, field_meta, resolve_pricing_label,
    variable_descriptors,
)
from ..templates import (
    TEMPLATE_MIME,
    read_required_fields,
    remove_template_file,
    store_template_file,
    validate_template_file,
    validate_template_type,
    write_required_fields,
)
from ..utils import log_action, now_str, safe_upload_path
from ._helpers import (
    allow_ticket, api_bp, api_login_required, api_permission_required, as_list,
    body, fail, ok, resolve_user,
)

# Template endpoints are used from two places: the contract editor (needs the
# contract-authoring permissions) and template management. Pure viewers and
# approvers must not enumerate templates, discover fields or trigger renders.
_CONTRACT_AUTHORING_PERMS = (
    "contract:create", "contract:update", "contract:external", "contract:signed_entry",
)
_TEMPLATE_VIEW_PERMS = ("template:manage", "template:read", "template:read")
_TEMPLATE_ACCESS_PERMS = _CONTRACT_AUTHORING_PERMS + _TEMPLATE_VIEW_PERMS


def _get_template(template_id):
    return get_db().execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()


def _template_access_error(template=None):
    """Enforce template-related permissions and the active flag.

    Template managers may preview inactive templates; contract authors may only
    use active ones. Returns a Flask response tuple or ``None``.
    """
    db = get_db()
    keys = user_permission_keys(db, resolve_user())
    if not (keys & set(_TEMPLATE_ACCESS_PERMS)):
        return fail("你没有权限使用模板。", 403)
    if template is not None and not template["is_active"] and not (
            keys & {"template:manage", "template:read"}):
        return fail("模板不存在或已停用。", 404)
    return None


def _render_rate_error():
    """Per-user sliding-window limit for expensive render/convert endpoints."""
    limit = current_app.config.get("TEMPLATE_RENDER_RATE_LIMIT", 60)
    window = current_app.config.get("TEMPLATE_RENDER_RATE_WINDOW", 60)
    user = resolve_user()
    allowed, retry_after = check_rate_limit(
        f"template-render:{user['id']}", limit, window
    )
    if allowed:
        return None
    response, status = fail("模板渲染操作过于频繁，请稍后再试。", 429)
    response.headers["Retry-After"] = str(retry_after)
    return response, status


def _resolve_seal(template, payload):
    """Decide whether a render request may stamp the company e-seal.

    Sealing is only allowed when the request is bound to a real contract the
    caller can edit, whose template matches and which opted into the seal.
    Without a valid ``contract_id`` the render is always unsealed (never
    defaulted to true), so this endpoint cannot mint sealed documents.
    Returns ``(use_seal, error_response)``.
    """
    if not isinstance(payload, dict) or not payload.get("seal"):
        return False, None
    raw_id = payload.get("contract_id")
    try:
        contract_id = int(raw_id) if raw_id not in (None, "", "null") else None
    except (TypeError, ValueError):
        contract_id = None
    if not contract_id:
        # A preview before the contract exists stays unsealed.
        return False, None
    db = get_db()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return False, fail("合同不存在。", 404)
    if contract["template_id"] != template["id"]:
        return False, fail("模板与合同不匹配，不能生成带章预览。", 422)
    if not can_edit_contract(resolve_user(), contract):
        return False, fail("你没有权限为该合同生成带章预览。", 403)
    if not contract["seal_enabled"]:
        return False, fail("该合同未启用电子章。", 409)
    return True, None


@api_bp.get("/templates")
@api_permission_required("template:read", "template:manage", "template:read")
def list_templates():
    db = get_db()
    keyword = (request.args.get("keyword") or "").strip()
    contract_type = (request.args.get("contract_type") or "").strip()
    group_name = (request.args.get("group_name") or "").strip()
    strict_group = (request.args.get("strict_group") or "") in ("1", "true", "True")
    raw_tags = request.args.getlist("tags") + request.args.getlist("tag")
    tags = []
    for item in raw_tags:
        for part in str(item or "").replace("，", ",").replace("、", ",").split(","):
            text = part.strip()
            if text and text not in tags:
                tags.append(text)
    clauses = ["1 = 1"]
    params = []
    if keyword:
        clauses.append("(t.name LIKE ? OR t.original_name LIKE ? OR t.group_name LIKE ?)")
        params.extend([f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"])
    if contract_type:
        clauses.append("t.contract_type = ?")
        params.append(contract_type)
    link_sql, link_params = link_filter(
        "template", "t", group_name, tags, strict_group=strict_group
    )
    clauses.append(link_sql)
    params.extend(link_params)
    rows = db.execute(
        f"""SELECT t.*, u.display_name AS creator_name
              FROM contract_template t
              LEFT JOIN user u ON u.id = t.created_by
             WHERE {' AND '.join(clauses)}
             ORDER BY t.id DESC""",
        params,
    ).fetchall()
    tags_by_id = tag_map(db, "template", [row["id"] for row in rows])
    items = []
    for row in rows:
        item = dict(row)
        item["tags"] = tags_by_id.get(row["id"], [])
        items.append(item)
    return ok({"items": items})


@api_bp.get("/templates/sample/download")
@api_permission_required("template:read", "template:manage", "template:read")
def download_sample_template():
    """Download an example DOCX that demonstrates the recommended layout."""
    data = build_sample_docx()
    return send_file(
        io.BytesIO(data),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name="合同模板示例.docx",
    )


@api_bp.get("/templates/sample/pdf/download")
@api_permission_required("template:read", "template:manage", "template:read")
def download_sample_pdf_template():
    """Download the same example layout as a text-layer PDF."""
    data = build_sample_pdf()
    return send_file(
        io.BytesIO(data),
        mimetype=TEMPLATE_MIME["pdf"],
        as_attachment=True,
        download_name="合同模板示例.pdf",
    )


@api_bp.get("/templates/pdf-engine")
@api_login_required
def pdf_engine_info():
    """Which engine turns Word bodies into PDF (visible to every user)."""
    from ..docx_to_pdf import describe

    return ok(describe())


@api_bp.get("/templates/system-vars")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def system_variables():
    """List the fixed variables the program fills into every template."""
    return ok({
        "items": variable_descriptors(),
        "company": read_company(),
    })


def _normalize_stored(stored_path, ext):
    """Rewrite legacy variable names inside a freshly stored template.

    DOCX only — PDF/DOC keep their binary layout and are left untouched.
    Returns the number of placeholders upgraded.
    """
    if (ext or "").lower() != "docx" or not stored_path:
        return 0
    absolute = safe_upload_path(stored_path)
    if not absolute or not os.path.isfile(absolute):
        return 0
    try:
        with open(absolute, "rb") as handle:
            data = handle.read()
        new_data, replaced, supported = normalize_file(data, ext)
        if supported and replaced:
            with open(absolute, "wb") as handle:
                handle.write(new_data)
        return replaced
    except OSError:
        return 0


def _template_document(template):
    """Absolute path of a template's stored file, or None when missing."""
    if not template or not template["stored_path"]:
        return None
    absolute = safe_upload_path(template["stored_path"])
    return absolute if absolute and os.path.isfile(absolute) else None


def _read_values(payload):
    """Normalise a values mapping from the JSON body into str->str."""
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, dict):
        return {}
    clean = {}
    for key, value in values.items():
        if value is None:
            continue
        name = str(key).strip()
        # Table fields carry a list of row objects; keep their structure so
        # the renderer can expand prototype rows. Scalars stay strings.
        if isinstance(value, (list, dict)):
            clean[name] = value
        else:
            clean[name] = str(value)
    return clean


def _resolve_values(payload):
    """Merge typed values with the program-filled fixed variables.

    The browser sends ``contract`` (title, dates, amount, counterparty ...) so
    company and counterparty details can be resolved server-side; the alias
    table then lives in exactly one place.
    """
    contract = resolve_pricing_label(
        get_db(),
        contract_context(
            payload.get("contract") if isinstance(payload, dict) else None
        ),
    )
    counterparty = None
    name = contract.get("counterparty")
    if name:
        row = get_db().execute(
            "SELECT * FROM counterparty WHERE name = ? LIMIT 1", (name,)
        ).fetchone()
        counterparty = dict(row) if row else None
    return apply_system_values(
        _read_values(payload), read_company(), counterparty, contract
    )


def _template_ext(template):
    return (template["stored_path"].rsplit(".", 1)[-1] if "." in
            template["stored_path"] else "").lower()


def _load_document_bytes(template):
    """Read a template's file bytes; return (data, error)."""
    absolute = _template_document(template)
    if absolute is None:
        return None, fail("模板文件已丢失。", 404)
    try:
        with open(absolute, "rb") as handle:
            return handle.read(), None
    except OSError as exc:
        return None, fail(f"无法读取模板文件：{exc}", 500)


def _load_paragraphs(template):
    """Read and parse a template into normalised paragraphs; (paras, error)."""
    data, error = _load_document_bytes(template)
    if error:
        return None, error
    try:
        return parse_document(data, _template_ext(template)), None
    except (OSError, ValueError) as exc:
        return None, fail(str(exc), 500)


def _discover_fields(template):
    """Return (fields, acro_form_fields, table_fields, error) for a template."""
    data, error = _load_document_bytes(template)
    if error:
        return None, None, None, error
    try:
        paragraphs = parse_document(data, _template_ext(template))
    except (OSError, ValueError) as exc:
        return None, None, None, fail(str(exc), 500)

    fields = extract_fields_from_paragraphs(paragraphs)
    tables = []
    if _template_ext(template) == "docx":
        xml = read_document_xml(data)
        if xml:
            tables = parse_table_fields(xml)
            # Column markers are inputs of the table editor, not separate
            # scalar fields. Hide them (and the row marker) from the normal
            # field list to avoid duplicate boxes on the contract form.
            hidden = set()
            for table in tables:
                hidden.add(table["name"])
                # Text extraction sees the marker syntax itself as a field
                # name (e.g. "列:服务内容"); hide those raw forms too.
                hidden.add(f"表格:{table['name']}")
                hidden.add(f"table:{table['name']}")
                for column in table["columns"]:
                    hidden.update((column, f"列:{column}", f"col:{column}"))
            fields = [field for field in fields if field["name"] not in hidden]
            fields.extend(tables)

    # Enrich PDF form-widget fields with their native type and choice options.
    acro = []
    if _template_ext(template) == "pdf":
        acro = extract_acroform_fields(data)
        by_name = {field["name"]: field for field in fields}
        for field in acro:
            existing = by_name.get(field["name"])
            if existing is not None:
                existing.update(field)
            else:
                fields.append(dict(field))
                by_name[field["name"]] = fields[-1]
    return fields, acro, tables, None


@api_bp.get("/templates/<int:template_id>/fields")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def template_fields(template_id):
    """Discover fillable fields in any supported template format.

    Sources: ``{{字段名}}`` placeholders in text, native AcroForm widgets in
    PDF templates, and ``{{表格:表格名}}`` prototype rows in DOCX tables.
    All are returned as name/kind(/columns/options) items.
    """
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    fields, acro, tables, error = _discover_fields(template)
    if error:
        return error
    required = read_required_fields(template)
    names = {field["name"] for field in fields}
    for field in fields:
        # Fields the program fills itself are never typed by hand.
        field.update(field_meta(field["name"]))
        field["required"] = field["name"] in required and not field.get("auto")
    reason = "" if fields else (
        "未检测到 {{字段名}} 占位符、{{表格:表格名}} 标记行或 PDF 表单域；"
        "请在模板中用双大括号标记填写位置，或用 Acrobat 等工具添加表单域。"
        + (" 扫描版 PDF 无文字层，无法识别。" if _template_ext(template) == "pdf" else "")
    )
    scalar_fields = [field for field in fields if field.get("kind") != "table"]
    if acro and scalar_fields:
        source = "mixed"
    elif acro:
        source = "acroform"
    elif tables and scalar_fields:
        source = "mixed"
    elif tables:
        source = "docx_table"
    elif fields:
        source = "placeholder"
    else:
        source = "none"
    return ok({
        "items": fields,
        "fillable": bool(fields),
        "source": source,
        # Configured names are filtered against the template so a typo or a
        # since-deleted field can never make a contract impossible to create.
        "required_fields": [name for name in required if name in names],
        "reason": reason,
    })


@api_bp.put("/templates/<int:template_id>/required-fields")
@api_permission_required("template:manage")
def set_template_required_fields(template_id):
    """Mark which template fields must be filled when a contract is created."""
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    fields, _acro, _tables, error = _discover_fields(template)
    if error:
        return error
    known = {field["name"] for field in fields}
    payload = body()
    raw = payload.get("fields")
    if raw is None:
        saved = payload.get("required_fields")
        raw = saved if isinstance(saved, list) else []
    selected = []
    ignored = []
    for item in raw:
        name = str(item).strip()
        if not name:
            continue
        if name in known and name not in selected:
            selected.append(name)
        elif name not in known:
            ignored.append(name)
    db = get_db()
    write_required_fields(db, template_id, selected)
    db.commit()
    log_action("template", "required_fields", object_id=template_id,
               detail=f"设置必填字段 {len(selected)} 个：{'、'.join(selected) or '无'}")
    message = f"已保存 {len(selected)} 个必填字段。"
    if ignored:
        message += f" 忽略未知字段：{'、'.join(ignored)}。"
    return ok({"required_fields": selected, "ignored": ignored}, message=message)


@api_bp.post("/templates/<int:template_id>/render")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def render_template(template_id):
    """Render a print-ready HTML preview of a filled template (any format)."""
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    limited = _render_rate_error()
    if limited:
        return limited
    paragraphs, error = _load_paragraphs(template)
    if error:
        return error
    html = build_preview_html(paragraphs, _resolve_values(body()), template["name"])
    log_action("template", "render_html", object_id=template_id,
               detail=f"预览模板 HTML：{template['name']}")
    return ok({"html": html, "name": template["name"]})


@api_bp.post("/templates/<int:template_id>/render/docx")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def render_template_docx(template_id):
    """Download the template with values filled in, as DOCX (any format).

    DOCX templates keep their native layout. PDF/DOC templates have no
    reliable in-place text editing, so their extracted text is rebuilt into a
    clean DOCX with the filled values.
    """
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    limited = _render_rate_error()
    if limited:
        return limited
    paragraphs, error = _load_paragraphs(template)
    if error:
        return error
    values = _resolve_values(body())
    try:
        if _template_ext(template) == "docx":
            absolute = _template_document(template)
            with open(absolute, "rb") as handle:
                filled = render_filled_docx(handle.read(), values)
        else:
            filled = build_filled_docx(paragraphs, values)
    except (OSError, ValueError) as exc:
        return fail(str(exc), 500)
    base = os.path.splitext(template["original_name"])[0] or template["name"]
    log_action("template", "render_docx", object_id=template_id,
               detail=f"渲染并下载 DOCX：{template['name']}")
    return send_file(
        io.BytesIO(filled),
        mimetype=TEMPLATE_MIME["docx"],
        as_attachment=True,
        download_name=f"{base}（已填写）.docx",
    )


@api_bp.post("/templates/<int:template_id>/render/pdf")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def render_template_pdf(template_id):
    """Preview the filled contract body as a PDF, without archiving it.

    Uses the exact same renderer as contract creation (``generate_body_pdf``),
    so the preview matches the body that will be archived on save. The PDF is
    returned inline so the browser can display it in a preview tab/iframe;
    values and fixed variables are resolved server-side from the payload.
    """
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    limited = _render_rate_error()
    if limited:
        return limited
    payload = body() or {}
    values = _resolve_values(payload)
    contract = payload.get("contract") if isinstance(payload, dict) else None
    title = ""
    if isinstance(contract, dict):
        title = str(contract.get("title") or "").strip()
    title = title or template["name"]

    from ..contract_body import generate_body_pdf

    # Sealing is opt-in AND bound to an editable contract; never defaulted.
    use_seal, seal_error = _resolve_seal(template, payload)
    if seal_error:
        return seal_error
    try:
        data = generate_body_pdf(template, values, title, seal=use_seal)
    except (OSError, ValueError):
        data = None
    if not data:
        return fail("无法生成 PDF 预览，请检查模板文件是否存在或内容是否为空。", 422)
    log_action("template", "render_pdf", object_id=template_id,
               detail=f"预览合同 PDF：{template['name']}，标题：{title}，"
                      f"盖章：{'是' if use_seal else '否'}")
    return send_file(
        io.BytesIO(data),
        mimetype="application/pdf",
        as_attachment=False,
        download_name="合同预览.pdf",
    )


@api_bp.post("/templates/<int:template_id>/print/html")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def print_template_html(template_id):
    """Build a print-ready HTML page containing the WPS-rendered contract.

    Printing a PDF from a script via the browser's built-in viewer is
    unreliable (the viewer is an async plugin and cross-window print() often
    hits the wrong page). Here the filled contract PDF is rasterised
    page-by-page and embedded as images in a plain HTML page with A4 @page
    rules, so opening the page reliably raises the print dialog and what gets
    printed is exactly the WPS layout.
    """
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    limited = _render_rate_error()
    if limited:
        return limited
    payload = body() or {}
    values = _resolve_values(payload)
    contract = payload.get("contract") if isinstance(payload, dict) else None
    title = ""
    if isinstance(contract, dict):
        title = str(contract.get("title") or "").strip()
    title = title or template["name"]

    kind = str(payload.get("kind") or "filled")
    if kind not in ("source", "filled"):
        kind = "filled"
    use_seal = False
    if kind == "source":
        raw, error = _load_document_bytes(template)
        if error:
            return error
        ext = _template_ext(template)
        if ext == "pdf":
            data = raw
        elif ext == "docx":
            from ..docx_to_pdf import convert_docx
            data = convert_docx(raw)
        else:
            from ..docx_to_pdf import convert_docx
            paragraphs, perr = _load_paragraphs(template)
            if perr:
                return perr
            try:
                data = convert_docx(build_filled_docx(paragraphs or [], {}))
            except (OSError, ValueError):
                data = None
        if not data or not data.startswith(b"%PDF"):
            return fail("无法生成模板打印页，请确认已安装 WPS / LibreOffice 排版引擎。", 422)
    else:
        from ..contract_body import generate_body_pdf
        use_seal, seal_error = _resolve_seal(template, payload)
        if seal_error:
            return seal_error
        try:
            data = generate_body_pdf(template, values, title, seal=use_seal)
        except (OSError, ValueError):
            data = None
        if not data:
            return fail("无法生成合同 PDF，请检查模板文件是否存在或内容是否为空。", 422)

    try:
        import base64
        import pymupdf
        doc = pymupdf.open(stream=data, filetype="pdf")
        pages = []
        for page in doc:
            pix = page.get_pixmap(dpi=150, alpha=False)
            encoded = base64.b64encode(pix.tobytes("png")).decode("ascii")
            pages.append(
                '<div class="print-page"><img src="data:image/png;base64,' + encoded + '"></div>'
            )
        doc.close()
    except Exception:
        return fail("无法生成打印页面。", 500)

    # The only inline script in the app triggers printing. Give it a one-time
    # nonce so the global strict script-src (no unsafe-inline) can stay in
    # force while this page still auto-opens the print dialog.
    nonce = secrets.token_urlsafe(18)
    html = (
        '<!doctype html><html><head><meta charset="utf-8"><title>打印合同</title>'
        '<style>'
        '@page{size:A4;margin:0}'
        'html,body{margin:0;padding:0;background:#fff}'
        '.print-page{width:208mm;margin:0 auto;page-break-after:always;break-after:page}'
        '.print-page:last-child{page-break-after:auto;break-after:auto}'
        '.print-page img{display:block;width:100%;height:auto}'
        '</style></head><body>'
        + "".join(pages)
        + '<script nonce="' + nonce + '">window.addEventListener("load",function(){'
          'setTimeout(function(){window.print()},300)})</script>'
        '</body></html>'
    )
    log_action("template", "print", object_id=template_id,
               detail=f"生成打印页：{template['name']}，kind={kind}，"
                      f"盖章：{'是' if use_seal else '否'}")
    response = Response(html, mimetype="text/html")
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; "
        "img-src data:; "
        "style-src 'unsafe-inline'; "
        f"script-src 'nonce-{nonce}'; "
        "base-uri 'none'"
    )
    return response


def _builtin_source_pdf(template, data, ext):
    """Offline fallback: render the original template with the built-in PDF
    writer when no WPS / LibreOffice / Word engine is installed.

    Placeholders stay verbatim (values are empty), matching the source view.
    Returns PDF bytes or ``None``.
    """
    from ..contract_body import _render_pdf

    if ext == "docx":
        from ..docx_headers import extract_headers
        from ..docx_images import extract_images
        from ..docx_blocks import parse_blocks

        xml = read_document_xml(data)
        if xml is None:
            return None
        blocks = parse_blocks(xml)
        if not any((b.get("text") or "").strip() or b.get("rows") for b in blocks):
            return None
        try:
            return _render_pdf(
                blocks=blocks, title=template["name"],
                images=extract_images(data), headers=extract_headers(data),
            )
        except Exception:
            return None
    try:
        paragraphs = parse_document(data, ext)
    except (OSError, ValueError):
        return None
    if not any((item.get("text") or "").strip() for item in paragraphs):
        return None
    try:
        return _render_pdf(paragraphs=paragraphs, title=template["name"])
    except Exception:
        return None


@api_bp.post("/templates/<int:template_id>/preview-source/pdf")
@api_permission_required(*_TEMPLATE_ACCESS_PERMS)
def preview_template_source_pdf(template_id):
    """Render the ORIGINAL template file to PDF with a real layout engine.

    The HTML preview (``/render``) only extracts text, so it can never match
    what WPS shows. Here the untouched upload is handed straight to the same
    WPS/LibreOffice engine used for the contract body: fonts, tables, images,
    indentation and pagination are preserved exactly as when the file is opened
    in WPS. ``{{字段}}`` placeholders stay verbatim because no values are
    filled — this is a preview of the template itself. When no office engine
    is installed the built-in PDF writer renders the same content as a
    fallback so the preview feature still works everywhere.
    """
    denied = _template_access_error()
    if denied:
        return denied
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    denied = _template_access_error(template)
    if denied:
        return denied
    limited = _render_rate_error()
    if limited:
        return limited
    data, error = _load_document_bytes(template)
    if error:
        return error
    ext = _template_ext(template)
    if ext == "pdf":
        # A PDF template is already the final layout; return it unchanged.
        pdf = data
    elif ext == "docx":
        from ..docx_to_pdf import convert_docx
        pdf = convert_docx(data)
        if not pdf:
            pdf = _builtin_source_pdf(template, data, ext)
    else:
        # DOC has no reliable in-place converter; rebuild a clean DOCX first.
        from ..docx_to_pdf import convert_docx
        paragraphs, perr = _load_paragraphs(template)
        if perr:
            return perr
        pdf = None
        try:
            filled = build_filled_docx(paragraphs or [], {})
            pdf = convert_docx(filled)
        except (OSError, ValueError):
            pdf = None
        if not pdf:
            pdf = _builtin_source_pdf(template, data, ext)
    if not pdf or not pdf.startswith(b"%PDF"):
        return fail("无法生成模板预览，请确认模板文件存在且内容不为空。", 422)
    log_action("template", "preview_source", object_id=template_id,
               detail=f"预览模板原始版式：{template['name']}")
    return send_file(
        io.BytesIO(pdf),
        mimetype="application/pdf",
        as_attachment=False,
        download_name="模板预览.pdf",
    )


def _validate_payload(db, template=None, replacing=False):
    """Return (name, contract_type, group_name, tags, upload, ext, errors)."""
    errors = []
    form = dict(request.form)
    from ..validators import validate_fields
    validate_fields(
        form, errors=errors,
        labels={"name": "模板名称", "group_name": "分组"},
        limits={"group_name": 50},
    )
    name = (request.form.get("name") or "").strip()
    if not name:
        errors.append("模板名称必填。")
    contract_type = (request.form.get("contract_type") or "").strip()
    validate_template_type(
        db, contract_type, errors,
        current=template["contract_type"] if template else None,
    )
    current_group = template["group_name"] if template else None
    current_tags = load_tags(db, "template", template["id"]) if template else None
    group_name, tags, errors = parse_links(
        db, request.form.get("group_name"), request.form.getlist("tags"),
        errors, current_group=current_group, current_tags=current_tags,
    )
    upload = request.files.get("file")
    ext = validate_template_file(upload, errors, required=template is None)
    if template is not None and not (upload and (upload.filename or "").strip()):
        upload = None  # editing without a new file keeps the current one
    file_name = (request.form.get("file_name") or "").strip() or None
    return name, contract_type, group_name, tags, upload, ext, file_name, errors


@api_bp.post("/templates")
@api_permission_required("template:manage")
def upload_template():
    db = get_db()
    user = resolve_user()
    name, contract_type, group_name, tags, upload, ext, file_name, errors = _validate_payload(db)
    if file_name:
        display_name, name_error = clean_display_name(file_name, upload.filename.strip())
        if name_error:
            errors.append(name_error)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    relative = store_template_file(upload, ext)
    upgraded = _normalize_stored(relative, ext)
    display_name = display_name if file_name else upload.filename.strip()
    cursor = db.execute(
        """INSERT INTO contract_template
             (name, contract_type, stored_path, original_name, group_name,
              is_active, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
        (name, contract_type, relative, display_name, group_name,
         user["id"], now_str()),
    )
    save_tags(db, "template", cursor.lastrowid, tags)
    db.commit()
    detail = f"上传模板 {name}"
    if upgraded:
        detail += f"，自动升级旧变量名 {upgraded} 处"
    log_action("template", "create", object_id=cursor.lastrowid, detail=detail)
    message = "模板已上传。"
    if upgraded:
        message += f" 已自动把 {upgraded} 处旧变量名升级为统一名称。"
    return ok({"id": cursor.lastrowid, "upgraded": upgraded}, message=message)


@api_bp.put("/templates/<int:template_id>")
@api_permission_required("template:manage")
def update_template(template_id):
    db = get_db()
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)

    name, contract_type, group_name, tags, upload, ext, file_name, errors = _validate_payload(
        db, template
    )
    base_name = upload.filename.strip() if upload else template["original_name"]
    display_name = base_name
    if file_name:
        display_name, name_error = clean_display_name(file_name, base_name)
        if name_error:
            errors.append(name_error)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    upgraded = 0
    if upload:
        new_path = store_template_file(upload, ext)
        upgraded = _normalize_stored(new_path, ext)
        remove_template_file(template["stored_path"])
    else:
        new_path = template["stored_path"]
    db.execute(
        """UPDATE contract_template
              SET name = ?, contract_type = ?, stored_path = ?, original_name = ?,
                  group_name = ?
            WHERE id = ?""",
        (name, contract_type, new_path, display_name, group_name, template_id),
    )
    save_tags(db, "template", template_id, tags)
    db.commit()
    log_action("template", "update", object_id=template_id,
               detail=f"编辑模板 {name}" + ("（已替换文件）" if upload else ""))
    return ok({"id": template_id}, message="模板已更新。")


@api_bp.patch("/templates/<int:template_id>/rename")
@api_bp.put("/templates/<int:template_id>/rename")
@api_permission_required("template:manage")
def rename_template_file(template_id):
    """Rename a template's displayed filename without replacing the file."""
    db = get_db()
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    payload = request.get_json(silent=True) or request.form.to_dict()
    raw = payload.get("name")
    if raw is None:
        raw = payload.get("original_name")
    new_name, error = clean_display_name(raw, template["original_name"])
    if error:
        return fail(error, 422)
    if new_name != template["original_name"]:
        db.execute(
            "UPDATE contract_template SET original_name = ? WHERE id = ?",
            (new_name, template_id),
        )
        db.commit()
        log_action("template", "rename", object_id=template_id,
                   detail=f"模板文件名改名：{template['original_name']} → {new_name}")
    return ok({"original_name": new_name},
              message=f"文件名已改为「{new_name}」。")


@api_bp.delete("/templates/<int:template_id>")
@api_permission_required("template:manage")
def delete_template(template_id):
    db = get_db()
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    db.execute("UPDATE contract SET template_id = NULL WHERE template_id = ?", (template_id,))
    db.execute("DELETE FROM template_tag WHERE template_id = ?", (template_id,))
    db.execute("DELETE FROM contract_template WHERE id = ?", (template_id,))
    db.commit()
    remove_template_file(template["stored_path"])
    log_action("template", "delete", object_id=template_id,
               detail=f"删除模板 {template['name']}")
    return ok(message="模板已删除，引用它的合同已解除关联。")


@api_bp.post("/templates/<int:template_id>/toggle")
@api_permission_required("template:manage")
def toggle_template(template_id):
    db = get_db()
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    new_value = 0 if template["is_active"] else 1
    db.execute(
        "UPDATE contract_template SET is_active = ? WHERE id = ?",
        (new_value, template_id),
    )
    db.commit()
    log_action("template", "update", object_id=template_id,
               detail=f"模板 {template['name']} 启用状态改为 {new_value}")
    return ok({"is_active": bool(new_value)}, message="模板状态已更新。")


@api_bp.get("/templates/<int:template_id>/download")
@allow_ticket("preview", lambda template_id: f"t:{template_id}")
@api_permission_required("template:read", "template:manage", "template:read")
def download_template(template_id):
    db = get_db()
    template = _get_template(template_id)
    if template is None:
        return fail("模板不存在。", 404)
    absolute = safe_upload_path(template["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("模板文件已丢失。", 404)
    ext = template["stored_path"].rsplit(".", 1)[-1].lower()
    log_action("template", "download", object_id=template_id,
               detail=f"下载模板 {template['name']}")
    return send_file(
        absolute,
        mimetype=TEMPLATE_MIME.get(ext, "application/octet-stream"),
        as_attachment=True,
        download_name=template["original_name"],
    )
