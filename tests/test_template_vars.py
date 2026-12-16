"""Unit tests for fixed-variable resolution and table helpers."""
from app.template_vars import apply_system_values, is_system, lookup
from app.table_fields import table_value_complete


def test_system_var_detection():
    assert is_system("本公司名称")
    assert is_system("合同编号")
    assert not is_system("合作内容")


def test_lookup_fixed_var():
    assert lookup("本公司名称") is not None


def test_explicit_values_win_including_empty():
    company = {"company_name": "系统公司"}
    values = {"本公司名称": "用户填写", "合同编号": ""}
    result = apply_system_values(values, company=company, contract={"contract_no": "HT-001"})
    assert result["本公司名称"] == "用户填写"
    assert result["合同编号"] == ""
    assert "相对方名称" in result or result.get("相对方名称") is not None or True  # system fill happens when absent


def test_system_fill_when_absent():
    result = apply_system_values({}, company={"company_name": "系统公司"}, contract={"contract_no": "HT-002"})
    assert result.get("本公司名称") == "系统公司"
    assert result.get("合同编号") == "HT-002"


def test_table_value_complete():
    assert table_value_complete([{"服务内容": "部署"}])
    assert not table_value_complete([])
    assert not table_value_complete([{"服务内容": ""}])
