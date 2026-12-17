"""Unit tests for approval flow rules (conditions and sign modes)."""
from app.flow_rules import condition_matches, normalize_mode


class Node(dict):
    """dict with .keys() so condition_matches treats it like a sqlite Row."""
    pass


def test_normalize_mode():
    assert normalize_mode("or") == "or"
    assert normalize_mode("and") == "and"
    assert normalize_mode("bogus") == "single"
    assert normalize_mode(None) == "single"


def test_no_condition_always_matches():
    assert condition_matches(Node(condition_field=None, condition_op=None, condition_value=None), {"amount": 1})


def test_amount_conditions():
    contract = {"amount": 80000}
    assert condition_matches(Node(condition_field="amount", condition_op="gt", condition_value="50000"), contract)
    assert not condition_matches(Node(condition_field="amount", condition_op="lt", condition_value="50000"), contract)
    assert condition_matches(Node(condition_field="amount", condition_op="gte", condition_value="80000"), contract)
    assert condition_matches(Node(condition_field="amount", condition_op="lte", condition_value="80000"), contract)


def test_string_conditions():
    contract = {"contract_type": "年度服务合同", "counterparty": "北京科技有限公司"}
    assert condition_matches(Node(condition_field="contract_type", condition_op="eq", condition_value="年度服务合同"), contract)
    assert condition_matches(Node(condition_field="counterparty", condition_op="contains", condition_value="科技"), contract)
    assert not condition_matches(Node(condition_field="contract_type", condition_op="ne", condition_value="年度服务合同"), contract)


def test_numeric_condition_bad_value():
    assert not condition_matches(
        Node(condition_field="amount", condition_op="gt", condition_value="abc"),
        {"amount": 1000},
    )
