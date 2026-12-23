"""Pricing-mode helpers shared by contract validation and statistics.

Six mutually exclusive modes: three payment modes (``fixed_total`` /
``unit_price`` / ``mixed``) and three receivable modes
(``receivable_fixed`` / ``receivable_unit`` / ``receivable_mixed``).
Each direction has the same three billing shapes: fixed amount, usage-based
(unit price rows only), and mixed (fixed amount + usage rows).
"""

RECEIVABLE_MODES = {"receivable_fixed", "receivable_unit", "receivable_mixed"}
PAYMENT_MODES = {"fixed_total", "unit_price", "mixed"}
UNIT_ONLY_MODES = {"unit_price", "receivable_unit"}
MIXED_MODES = {"mixed", "receivable_mixed"}
FIXED_MODES = {"fixed_total", "receivable_fixed"}
FEE_ITEM_MODES = UNIT_ONLY_MODES | MIXED_MODES


def is_receivable(value):
    return value in RECEIVABLE_MODES


def is_unit_only(value):
    return value in UNIT_ONLY_MODES


def is_mixed(value):
    return value in MIXED_MODES


def uses_fee_items(value):
    return value in FEE_ITEM_MODES


def direction_label(value):
    return "收款" if is_receivable(value) else "付款"
