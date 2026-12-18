"""Unit tests for amount → Chinese uppercase conversion and the template variable."""
from app.money_text import amount_to_chinese
from app import template_vars as tv
from app import legacy_vars


def test_amount_to_chinese_basics():
    assert amount_to_chinese("0") == "零元整"
    assert amount_to_chinese(0) == "零元整"
    assert amount_to_chinese("1") == "壹元整"
    assert amount_to_chinese("1.00") == "壹元整"
    assert amount_to_chinese("10") == "壹拾元整"
    assert amount_to_chinese("100") == "壹佰元整"
    assert amount_to_chinese("101") == "壹佰零壹元整"
    assert amount_to_chinese("1234.56") == "壹仟贰佰叁拾肆元伍角陆分"


def test_amount_to_chinese_zero_handling():
    assert amount_to_chinese("1001") == "壹仟零壹元整"
    assert amount_to_chinese("1010") == "壹仟零壹拾元整"
    assert amount_to_chinese("10001") == "壹万零壹元整"
    assert amount_to_chinese("10010") == "壹万零壹拾元整"
    assert amount_to_chinese("100100") == "壹拾万零壹佰元整"
    assert amount_to_chinese("1000100") == "壹佰万零壹佰元整"
    assert amount_to_chinese("100000001") == "壹亿零壹元整"
    assert amount_to_chinese("100010000") == "壹亿零壹万元整"
    assert amount_to_chinese("1001000000") == "壹拾亿零壹佰万元整"


def test_amount_to_chinese_decimals():
    assert amount_to_chinese("0.5") == "零元伍角整"
    assert amount_to_chinese("0.05") == "零元零伍分"
    assert amount_to_chinese("0.55") == "零元伍角伍分"
    assert amount_to_chinese("1.05") == "壹元零伍分"
    assert amount_to_chinese("1.5") == "壹元伍角整"
    assert amount_to_chinese("1.55") == "壹元伍角伍分"
    # Half-up rounding to 2 decimals
    assert amount_to_chinese("1.005") == "壹元零壹分"
    assert amount_to_chinese("1.004") == "壹元整"


def test_amount_to_chinese_large_and_sign():
    assert amount_to_chinese("123456789.12") == (
        "壹亿贰仟叁佰肆拾伍万陆仟柒佰捌拾玖元壹角贰分"
    )
    assert amount_to_chinese("999999999999999.99") == (
        "玖佰玖拾玖万亿玖仟玖佰玖拾玖亿玖仟玖佰玖拾玖万玖仟玖佰玖拾玖元玖角玖分"
    )
    assert amount_to_chinese("-5.2") == "负伍元贰角整"


def test_amount_to_chinese_accepts_common_formats():
    assert amount_to_chinese(1234.5) == "壹仟贰佰叁拾肆元伍角整"
    assert amount_to_chinese(" 1,234.50 ") == "壹仟贰佰叁拾肆元伍角整"
    assert amount_to_chinese("¥100") == "壹佰元整"


def test_amount_to_chinese_invalid_is_empty():
    for value in (None, "", "   ", "abc", "12a", "NaN", "Infinity"):
        assert amount_to_chinese(value) == ""


def test_template_variable_registered():
    names = {item["name"]: item for item in tv.variable_descriptors()}
    assert "合同金额大写" in names
    assert names["合同金额大写"]["source"] == "contract.amount_upper"
    assert names["合同金额大写"]["group"] == "合同"
    meta = tv.field_meta("合同金额大写")
    assert meta["auto"] is True
    assert meta["auto_source"] == "contract.amount_upper"


def test_system_values_derive_amount_upper():
    values = tv.system_values(contract={"amount": "1234.56", "title": "测试"})
    assert values["合同金额大写"] == "壹仟贰佰叁拾肆元伍角陆分"
    assert tv.system_values(contract={"amount": ""})["合同金额大写"] == ""
    assert tv.system_values(contract={})["合同金额大写"] == ""


def test_apply_system_values_respects_manual_override():
    merged = tv.apply_system_values({}, contract={"amount": "100"})
    assert merged["合同金额大写"] == "壹佰元整"
    manual = tv.apply_system_values({"合同金额大写": "手工大写"}, contract={"amount": "100"})
    assert manual["合同金额大写"] == "手工大写"


def test_legacy_amount_upper_alias():
    assert legacy_vars.canonical_name("金额大写") == "合同金额大写"
    assert legacy_vars.canonical_name("合同金额中文大写") == "合同金额大写"
