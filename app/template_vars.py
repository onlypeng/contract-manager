"""Fixed template variables the program fills in automatically.

Exactly one name per source — no aliases, so there is only one way to write a
variable in a template:

* our own company profile   → ``本公司名称`` ...
* the selected counterparty → ``相对方名称`` ...
* the contract itself       → ``合同编号``, ``合同金额``, ``开始日期`` ...

Every entry exposes an ``auto_source`` of the form ``scope.field`` so the front
end resolves values locally (for the live "auto-filled" panel) while the back
end injects the same values when a contract is saved or rendered.
"""
from .company import COMPANY_FIELDS
from .money_text import amount_to_chinese

# (scope, field, variable name, group, label shown in the UI)
_VARIABLE_TABLE = [
    # -- our company -------------------------------------------------------
    ("company", "company_name", "本公司名称", "本公司", "公司名称"),
    ("company", "company_credit_code", "本公司统一社会信用代码", "本公司", "统一社会信用代码"),
    ("company", "company_address", "本公司地址", "本公司", "注册地址"),
    ("company", "company_legal_person", "本公司法定代表人", "本公司", "法定代表人"),
    ("company", "company_phone", "本公司电话", "本公司", "联系电话"),
    ("company", "company_email", "本公司邮箱", "本公司", "电子邮箱"),
    ("company", "company_bank_name", "本公司开户行", "本公司", "开户银行"),
    ("company", "company_bank_account", "本公司银行账号", "本公司", "银行账号"),
    # -- counterparty ------------------------------------------------------
    ("counterparty", "name", "相对方名称", "相对方", "相对方名称"),
    ("counterparty", "tax_no", "相对方统一社会信用代码", "相对方", "统一社会信用代码"),
    ("counterparty", "address", "相对方地址", "相对方", "地址"),
    ("counterparty", "contact_person", "相对方联系人", "相对方", "联系人"),
    ("counterparty", "contact_phone", "相对方电话", "相对方", "联系电话"),
    ("counterparty", "email", "相对方邮箱", "相对方", "电子邮箱"),
    ("counterparty", "bank_name", "相对方开户行", "相对方", "开户银行"),
    ("counterparty", "bank_account", "相对方银行账号", "相对方", "银行账号"),
    # -- contract ----------------------------------------------------------
    ("contract", "contract_no", "合同编号", "合同", "合同编号"),
    ("contract", "title", "合同标题", "合同", "合同标题"),
    ("contract", "contract_type", "合同类型", "合同", "合同类型"),
    ("contract", "amount", "合同金额", "合同", "合同金额（暂定/上限）"),
    ("contract", "amount_upper", "合同金额大写", "合同", "合同金额（中文大写）"),
    ("contract", "pricing_type", "计价方式", "合同", "计价方式（固定总价/按单价计费）"),
    ("contract", "unit_price", "单价", "合同", "单价（按单价计费时）"),
    ("contract", "unit_price_upper", "单价大写", "合同", "单价（中文大写）"),
    ("contract", "price_unit", "计价单位", "合同", "计价单位（如 吨）"),
    ("contract", "currency", "币种", "合同", "币种"),
    ("contract", "start_date", "开始日期", "合同", "开始日期"),
    ("contract", "signed_date", "签订日期", "合同", "签订日期"),
    ("contract", "end_date", "结束日期", "合同", "结束日期"),
    ("contract", "department", "所属部门", "合同", "所属部门"),
    ("contract", "remark", "备注", "合同", "备注"),
]

# variable name -> descriptor
SYSTEM_VARIABLES = {
    name: {"scope": scope, "field": field, "group": group, "label": label}
    for scope, field, name, group, label in _VARIABLE_TABLE
}

CONTRACT_KEYS = (
    "contract_no", "title", "contract_type", "counterparty", "amount",
    "pricing_type", "unit_price", "price_unit",
    "currency", "start_date", "signed_date", "end_date", "department", "remark",
)


def variable_descriptors():
    """Variable list in declaration order, for the guide and UI hints."""
    return [
        {
            "name": name,
            "source": f"{scope}.{field}",
            "group": group,
            "label": label,
        }
        for scope, field, name, group, label in _VARIABLE_TABLE
    ]


def contract_context(source):
    """Normalise a contract row or payload dict into the keys we resolve."""
    if not source:
        return {}
    context = {}
    for key in CONTRACT_KEYS:
        try:
            context[key] = source[key]
        except (KeyError, IndexError, TypeError):
            context[key] = None
    return context


def resolve_pricing_label(db, context):
    """Replace the ``pricing_type`` code in a context with its dictionary label.

    Stored contracts keep the machine code (e.g. ``unit_price``) for logic, but
    a rendered document should read "按单价计费". Safe to call repeatedly: an
    already-resolved label simply fails the dictionary lookup and is kept.
    """
    if not context or not context.get("pricing_type"):
        return context
    from .dictionaries import dict_label
    code = context["pricing_type"]
    label = dict_label(db, "pricing_type", code, default=code)
    context = dict(context)
    context["pricing_type"] = label
    return context


def lookup(name):
    """Return the descriptor for a variable name, or ``None``."""
    return SYSTEM_VARIABLES.get(str(name or "").strip())


def is_system(name):
    return lookup(name) is not None


def _scope_value(scope, field, company, counterparty, contract):
    if scope == "company":
        return (company or {}).get(field, "")
    if scope == "counterparty":
        value = (counterparty or {}).get(field, "")
        # A counterparty typed without a master record still has a name on the
        # contract, so fall back to it rather than leaving the variable empty.
        if not value and field == "name":
            value = (contract or {}).get("counterparty", "")
        return value
    if scope == "contract":
        if field == "amount_upper":
            # Derived variable: Chinese uppercase text of the entered amount.
            return amount_to_chinese((contract or {}).get("amount"))
        if field == "unit_price_upper":
            # Derived variable: Chinese uppercase of the unit price.
            return amount_to_chinese((contract or {}).get("unit_price"))
        return (contract or {}).get(field, "")
    return ""


def _format(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:g}"
    return str(value).strip()


def system_values(company=None, counterparty=None, contract=None):
    """Return ``{variable name: value}`` for every known variable."""
    values = {}
    for name, meta in SYSTEM_VARIABLES.items():
        raw = _scope_value(meta["scope"], meta["field"], company, counterparty, contract)
        values[name] = _format(raw)
    return values


def apply_system_values(values, company=None, counterparty=None, contract=None):
    """Fill system variables as defaults, but let user-entered values win.

    Automatic fields are pre-resolved from the company / counterparty /
    contract profile and shown in the editor. The user may manually override
    any of them (including clearing one); a key explicitly present in ``values``
    is honoured even when empty, while the resolved system value only fills
    variables the user did not provide at all.
    """
    merged = dict(values or {})
    for name, value in system_values(company, counterparty, contract).items():
        if name not in merged and value:
            merged[name] = value
    return merged


def field_meta(name):
    """Metadata block attached to a discovered template field."""
    meta = lookup(name)
    if meta is None:
        return {}
    return {
        "auto": True,
        "auto_source": f"{meta['scope']}.{meta['field']}",
        "auto_group": meta["group"],
        "auto_label": meta["label"],
    }


def company_field_labels():
    """Labels for the company settings form."""
    return [{"key": key, "label": label} for key, label in COMPANY_FIELDS]
