/**
 * 计价方式（6 种）：付款类 3 种 + 收款类 3 种。
 * 付款：fixed_total 付款 / unit_price 付款按量 / mixed 付款+付款按量
 * 收款：receivable_fixed 收款 / receivable_unit 收款按量 /
 *       receivable_mixed 收款+收款按量
 * 与后端 app/pricing.py 保持同一套判定口径。
 */
export const PAYMENT_MODES = new Set(["fixed_total", "unit_price", "mixed"]);
export const RECEIVABLE_MODES = new Set([
  "receivable_fixed",
  "receivable_unit",
  "receivable_mixed",
]);
export const UNIT_ONLY_MODES = new Set(["unit_price", "receivable_unit"]);
export const MIXED_MODES = new Set(["mixed", "receivable_mixed"]);
export const FEE_ITEM_MODES = new Set([
  "unit_price",
  "mixed",
  "receivable_unit",
  "receivable_mixed",
]);

export function isReceivableMode(value) {
  return RECEIVABLE_MODES.has(value);
}

export function isUnitOnlyMode(value) {
  return UNIT_ONLY_MODES.has(value);
}

export function isMixedMode(value) {
  return MIXED_MODES.has(value);
}

export function usesFeeItems(value) {
  return FEE_ITEM_MODES.has(value);
}

export function pricingDirection(value) {
  return isReceivableMode(value) ? "收款" : "付款";
}

export function pricingAmountLabel(value) {
  return isReceivableMode(value) ? "收款金额" : "付款金额";
}

export function pricingModeHint(value) {
  const direction = pricingDirection(value);
  if (isUnitOnlyMode(value)) {
    return `${direction}按量：合同金额留空，仅登记各处理项目的计价依据（固定单价如污泥 800 元/吨，或交易时市场行情价）；实际消费金额不参与统计。`;
  }
  if (isMixedMode(value)) {
    return `${direction}+${direction}按量：填写${direction}金额（计入统计）并登记各处理项目单价；处理费仅作商务条款，不计入统计。`;
  }
  const verb = direction === "收款" ? "应收" : "应付";
  return `${direction}：金额即签约${verb}金额，计入台账、看板与金额大写；不登记处理费单价。`;
}
