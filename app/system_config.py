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


TABLE_PAGE_SIZE_TYPE = "table_page_size"
DEFAULT_PAGE_SIZE_OPTIONS = (10, 20, 50, 100)
DEFAULT_PAGE_SIZE = 20


def table_page_size_config(db):
    """Read table pagination sizes from the 表格每页条数 dictionary.

    The dictionary type ``table_page_size`` works like 性别 / 币种: every
    active entry's ``value`` is a selectable per-page count, and the entry
    flagged ``is_default`` is the initial per-page size. Malformed or
    out-of-range values are ignored; with no usable entries the built-in
    defaults (10/20/50/100, default 20) are returned.
    """
    rows = dict_options(db, TABLE_PAGE_SIZE_TYPE)
    sizes = []
    default = None
    for row in rows:
        raw = str(row.get("value") or "").strip()
        if not raw.isdigit():
            continue
        number = int(raw)
        if not (1 <= number <= 200):
            continue
        if number not in sizes:
            sizes.append(number)
        if row.get("is_default") and default is None:
            default = number
    if not sizes:
        return {
            "page_sizes": list(DEFAULT_PAGE_SIZE_OPTIONS),
            "default_page_size": DEFAULT_PAGE_SIZE,
        }
    sizes.sort()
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
