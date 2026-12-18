"""Upgrade legacy template variable names to the canonical set.

Templates written before the naming cleanup use names such as ``甲方名称`` or
``签署日期`` that no longer resolve. Rather than keeping aliases alive in the
variable registry (which caused exactly the confusion the cleanup removed),
stored templates are rewritten once so every template speaks the same
vocabulary.

Only DOCX files can be rewritten safely: their text lives in XML text nodes.
PDF / DOC templates are reported as unsupported so the caller can warn.
"""
import io
import re
import zipfile

DOCUMENT_PART = "word/document.xml"
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]{1,120}?)\s*\}\}")
TEXT_NODE_RE = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)", re.S)

# legacy name -> canonical name
LEGACY_MAP = {
    # our company
    "公司名称": "本公司名称",
    "我方名称": "本公司名称",
    "甲方名称": "本公司名称",
    "甲方": "本公司名称",
    "委托方名称": "本公司名称",
    "委托方": "本公司名称",
    "公司地址": "本公司地址",
    "我方地址": "本公司地址",
    "公司法定代表人": "本公司法定代表人",
    "法定代表人": "本公司法定代表人",
    "公司电话": "本公司电话",
    "公司邮箱": "本公司邮箱",
    "公司开户行": "本公司开户行",
    "公司银行账号": "本公司银行账号",
    "本公司账号": "本公司银行账号",
    # counterparty
    "乙方名称": "相对方名称",
    "乙方": "相对方名称",
    "受托方名称": "相对方名称",
    "受托方": "相对方名称",
    "对方名称": "相对方名称",
    "对方单位": "相对方名称",
    "客户名称": "相对方名称",
    "供应商名称": "相对方名称",
    "相对方": "相对方名称",
    "对方地址": "相对方地址",
    "对方联系人": "相对方联系人",
    "对方电话": "相对方电话",
    "对方邮箱": "相对方邮箱",
    "对方开户行": "相对方开户行",
    "对方银行账号": "相对方银行账号",
    # contract
    "合同号": "合同编号",
    "标题": "合同标题",
    "合同名称": "合同标题",
    "金额": "合同金额",
    "总价": "合同金额",
    "合同总价": "合同金额",
    "金额大写": "合同金额大写",
    "金额中文大写": "合同金额大写",
    "合同金额中文大写": "合同金额大写",
    "结算币种": "币种",
    "生效日期": "开始日期",
    "起始日期": "开始日期",
    "签署日期": "签订日期",
    "签约日期": "签订日期",
    "到期日期": "结束日期",
    "终止日期": "结束日期",
    "部门": "所属部门",
    # account details used to be bare names; they refer to our own account
    "开户行": "本公司开户行",
    "银行账号": "本公司银行账号",
}


def canonical_name(name):
    """Return the canonical name for a legacy variable name."""
    return LEGACY_MAP.get(str(name or "").strip(), "")


def _rewrite_text(text, counter):
    def repl(match):
        name = match.group(1).strip()
        canonical = LEGACY_MAP.get(name)
        if canonical and canonical != name:
            counter[0] += 1
            return "{{" + canonical + "}}"
        return match.group(0)

    return PLACEHOLDER_RE.sub(repl, text)


def normalize_docx(data):
    """Rewrite placeholder names inside a DOCX; returns (bytes, replaced)."""
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        return data, 0
    if DOCUMENT_PART not in source.namelist():
        return data, 0
    xml = source.read(DOCUMENT_PART).decode("utf-8", "replace")
    counter = [0]

    def node_repl(match):
        open_tag, inner, close_tag = match.groups()
        return open_tag + _rewrite_text(inner, counter) + close_tag

    # Only touch text nodes so run properties and markup stay untouched.
    new_xml = TEXT_NODE_RE.sub(node_repl, xml)
    if counter[0] == 0:
        return data, 0

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            payload = source.read(item.filename)
            if item.filename == DOCUMENT_PART:
                payload = new_xml.encode("utf-8")
            target.writestr(item, payload)
    source.close()
    return buffer.getvalue(), counter[0]


def normalize_file(data, ext):
    """Normalise a template file; returns (bytes, replaced, supported)."""
    if (ext or "").lower() == "docx":
        new_data, count = normalize_docx(data)
        return new_data, count, True
    return data, 0, False


def legacy_names_in_text(text):
    """List legacy variable names present in raw text (for PDF/DOC warnings)."""
    found = []
    for match in PLACEHOLDER_RE.finditer(text or ""):
        name = match.group(1).strip()
        if name in LEGACY_MAP and name not in found:
            found.append(name)
    return found
