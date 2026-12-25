/** 处理费用明细的创建、序列化与校验（两个录入表单共用）。 */
import { isNonNegativeAmount } from "./validators";

export function isMarketFeeRow(row) {
  return (row?.pricing_basis || "fixed") === "market";
}

export function createFeeItem() {
  return {
    item_name: "",
    pricing_basis: "fixed",
    unit_price: "",
    price_unit: "",
    price_note: "",
  };
}

export function normalizeFeeItems(items) {
  return (items || []).map((row) => ({
    item_name: row.item_name || "",
    pricing_basis: row.pricing_basis || "fixed",
    unit_price: row.unit_price ?? "",
    price_unit: row.price_unit || "",
    price_note: row.price_note || "",
  }));
}

export function serializeFeeItems(rows) {
  return (rows || []).map((row) => ({
    item_name: row.item_name,
    pricing_basis: row.pricing_basis || "fixed",
    unit_price: row.unit_price,
    price_unit: row.price_unit || "",
    price_note: row.price_note || "",
  }));
}

/** Returns the first validation message, or "" when valid. */
export function validateFeeItems(rows) {
  if (!rows || !rows.length) return "请至少填写一项处理费用。";
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (!String(row.item_name || "").trim()) {
      return `处理费用第 ${i + 1} 项请选择处理项目。`;
    }
    if (!isMarketFeeRow(row) && !isNonNegativeAmount(row.unit_price)) {
      return `处理费用第 ${i + 1} 项的单价必须是数字（可为 0，最多两位小数）。`;
    }
  }
  return "";
}
