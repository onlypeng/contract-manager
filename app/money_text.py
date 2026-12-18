"""Convert a numeric amount into Chinese uppercase (人民币大写) text.

Used by template variables such as ``合同金额大写`` so a template can write
``{{合同金额大写}}`` and get ``壹仟贰佰叁拾肆元伍角陆分`` automatically from
the contract amount entered by the user.

Rules follow common Chinese contract / cheque conventions:
    * digits use 零壹贰叁肆伍陆柒捌玖 and units 拾佰仟 / 万 / 亿 / 万亿
    * consecutive zeros collapse into a single 零; trailing zeros are dropped
    * decimals are rounded half-up to 2 digits (角 / 分)
    * when 分 is 0, the result ends with 整 (e.g. 壹元伍角整 / 壹佰元整)
    * when 角 is 0 but 分 is not, a 零 is inserted (e.g. 壹元零伍分)
    * zero amount -> 零元整; negative -> 负 prefix
    * empty / non-numeric input -> "" so an unfilled amount stays empty
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
CN_UNITS = ("", "拾", "佰", "仟")
CN_SECTIONS = ("", "万", "亿", "万亿", "亿亿")


def _section_to_chinese(section: int) -> str:
    """Convert 0..9999 into its Chinese uppercase form without leading zeros."""
    result = ""
    zero_pending = False
    for pos in range(3, -1, -1):
        digit = (section // (10 ** pos)) % 10
        if digit == 0:
            if result:
                zero_pending = True
            continue
        if zero_pending:
            result += "零"
            zero_pending = False
        result += CN_DIGITS[digit] + CN_UNITS[pos]
    return result


def _integer_to_chinese(number: int) -> str:
    """Convert a non-negative integer into Chinese uppercase digits."""
    if number == 0:
        return "零"
    groups = []
    n = number
    while n > 0:
        groups.append(n % 10000)
        n //= 10000
    parts = []
    need_zero = False
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if group == 0:
            if parts:
                need_zero = True
            continue
        text = _section_to_chinese(group)
        # A section below 1000 after a higher section needs a bridging 零,
        # e.g. 10001 -> 壹万零壹, 1000100 -> 壹佰万零壹佰.
        if parts and (need_zero or group < 1000):
            parts.append("零")
        unit = CN_SECTIONS[index] if index < len(CN_SECTIONS) else CN_SECTIONS[-1]
        parts.append(text + unit)
        need_zero = False
    return "".join(parts)


def amount_to_chinese(value) -> str:
    """Return the Chinese uppercase text for an amount, or "" when invalid."""
    if value is None:
        return ""
    text = str(value).strip().replace(",", "").replace("，", "").replace(" ", "")
    if text.startswith(("¥", "￥")):
        text = text[1:]
    if not text:
        return ""
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return ""
    if not amount.is_finite():
        return ""
    negative = amount < 0
    amount = abs(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    cents = int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if cents == 0:
        return "零元整"

    integer_part = cents // 100
    jiao = (cents // 10) % 10
    fen = cents % 10

    parts = [_integer_to_chinese(integer_part) + "元"]
    if jiao == 0 and fen == 0:
        parts.append("整")
    else:
        if jiao > 0:
            parts.append(CN_DIGITS[jiao] + "角")
        else:
            parts.append("零")
        if fen > 0:
            parts.append(CN_DIGITS[fen] + "分")
        else:
            parts.append("整")
    return ("负" if negative else "") + "".join(parts)
