"""System-wide single-value settings stored in 数据字典 → 系统配置.

The dictionary type ``system_config`` owns one entry per setting:
``value`` is the setting key, ``label`` its display name and ``remark`` the
configured value.  Values are read through the helpers below with safe
fallbacks so a missing/deleted entry never breaks the application.
"""
from .dictionaries import dict_options

SYSTEM_CONFIG_TYPE = "system_config"

# (key, label, default value, description)
DEFAULT_SYSTEM_CONFIG = (
    (
        "attachment_max_count",
        "附件数量上限（个/合同）",
        "20",
        "单个合同允许上传的普通附件总数上限",
    ),
    (
        "attachment_max_size_mb",
        "附件大小上限（MB/个）",
        "20",
        "单个普通附件的大小上限，单位 MB",
    ),
    (
        "contract_max_size_mb",
        "合同大小上限（MB/合同）",
        "500",
        "单份合同全部文件（盖章件、正文、附件等）的合计大小上限，单位 MB；0 表示不限制",
    ),
    (
        "contract_max_count",
        "合同数量上限（份）",
        "0",
        "系统中合同总数上限；0 表示不限制",
    ),
    (
        "table_page_size_options",
        "表格每页条数选项",
        "10,20,50,100",
        "各列表表格分页的「每页条数」可选项，英文逗号分隔的正整数（如 10,20,50,100）",
    ),
    (
        "table_default_page_size",
        "表格默认每页条数",
        "20",
        "各列表表格分页默认每页显示的条数；需为「表格每页条数选项」中的值，否则回退到第一个选项",
    ),
)
SYSTEM_CONFIG_DEFAULTS = {key: default for key, _label, default, _desc in DEFAULT_SYSTEM_CONFIG}


def _raw_value(db, key):
    row = db.execute(
        "SELECT remark FROM dict_entry "
        "WHERE type_code = ? AND value = ? AND is_active = 1",
        (SYSTEM_CONFIG_TYPE, key),
    ).fetchone()
    if row is None:
        return None
    return (row["remark"] or "").strip()


def get_config(db, key, default=None):
    fallback = SYSTEM_CONFIG_DEFAULTS.get(key, "") if default is None else str(default)
    value = _raw_value(db, key)
    if value is None or value == "":
        return fallback
    return value


def get_int_config(db, key, minimum=0, maximum=None):
    raw = get_config(db, key)
    try:
        number = int(str(raw).strip())
    except (TypeError, ValueError):
        number = int(SYSTEM_CONFIG_DEFAULTS.get(key, "0") or 0)
    if minimum is not None and number < minimum:
        number = minimum
    if maximum is not None and number > maximum:
        number = maximum
    return number


def system_config_options(db):
    return dict_options(db, SYSTEM_CONFIG_TYPE, include_inactive=True)


def table_page_size_config(db):
    """Read table pagination sizes from 系统配置 with safe fallbacks.

    Returns ``{"page_sizes": [sorted ints], "default_page_size": int}``.
    Malformed/empty options fall back to 10/20/50/100; a default not present
    in the option list falls back to the smallest option.
    """
    raw = get_config(db, "table_page_size_options")
    sizes = []
    for part in str(raw).replace("，", ",").split(","):
        part = part.strip()
        if not part.isdigit():
            continue
        number = int(part)
        if 1 <= number <= 200 and number not in sizes:
            sizes.append(number)
    if not sizes:
        sizes = [10, 20, 50, 100]
    sizes.sort()
    default = get_int_config(db, "table_default_page_size", minimum=1, maximum=200)
    if default not in sizes:
        default = sizes[0]
    return {"page_sizes": sizes, "default_page_size": default}


def contract_count_limit_error(db):
    """Return a validation message when the contract quota is exhausted."""
    limit = get_int_config(db, "contract_max_count", minimum=0)
    if limit <= 0:
        return None
    total = db.execute("SELECT COUNT(*) AS c FROM contract").fetchone()["c"]
    if total >= limit:
        return (
            f"合同数量已达到系统配置上限（{limit} 份），"
            "请在数据字典「系统配置」中调整合同数量上限或清理历史合同。"
        )
    return None
