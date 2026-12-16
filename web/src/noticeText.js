// 审批提醒相关文案集中定义，避免各页面措辞/量词不一致。
// 统一口径：待办审批事项统一称「待我审批」，量词统一用「项」。
export const TODO_LABEL = "待我审批";
export const TODO_UNIT = "项";

export const todoBadge = (count) => `${count} ${TODO_UNIT}${TODO_LABEL}`;
export const todoBellTitle = (count) =>
  count ? `通知中心 · ${todoBadge(count)}` : "通知中心";
export const todoPopupTitle = "待我审批提醒";
export const todoPopupMessage = (count) =>
  `你有 ${count} ${TODO_UNIT}合同待我审批，请及时处理。`;
export const todoEmpty = "当前没有待我审批的事项";
