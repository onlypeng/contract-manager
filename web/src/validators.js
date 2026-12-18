/** Format validators mirroring app/validators.py (characteristic fields only).
 *
 * FIELD_RULES is the single client-side source of truth for
 * "field key -> format rule". Every form calls firstFieldError(form) / 
 * fieldErrors(form) before submitting, so the browser and the API reject the
 * exact same input with the exact same wording.
 */

const PHONE_RE = /^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}(?:-\d{1,6})?)$/;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const CREDIT_CODE_RE = /^[0-9A-HJ-NPQRTUWXY]{18}$/;
const BANK_ACCOUNT_RE = /^\d[\d ]{6,24}\d$/;
const AMOUNT_RE = /^-?\d+(?:\.\d{1,2})?$/;
const CODE_RE = /^[A-Za-z0-9_.-]{1,60}$/;
const USERNAME_RE = /^[^\s@]{2,64}$/;
const HOST_RE = /^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*|\d{1,3}(?:\.\d{1,3}){3})$/;
const HTTP_URL_RE = /^https?:\/\/[^\s/$.?#].[^\s]*$/i;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const INT_RE = /^-?\d+$/;

const text = (v) => String(v ?? "").trim();

export const isPhone = (v) => PHONE_RE.test(text(v));
export const isEmail = (v) => EMAIL_RE.test(text(v));
export const parseRecipients = (v) =>
  text(v).replace(/[,;\n]/g, " ").split(/\s+/).filter(Boolean);
export const isEmailList = (v) =>
  Array.isArray(v) ? v.every(isEmail) : parseRecipients(v).every(isEmail);
export const isCreditCode = (v) =>
  CREDIT_CODE_RE.test(text(v).toUpperCase().replace(/\s/g, ""));
export const isBankAccount = (v) =>
  BANK_ACCOUNT_RE.test(text(v).replace(/\s/g, ""));
export const isAmount = (v) => {
  const t = text(v).replace(/,/g, "");
  return Boolean(t) && AMOUNT_RE.test(t);
};
export const isNonNegativeAmount = (v) => {
  const t = text(v).replace(/,/g, "");
  return Boolean(t) && AMOUNT_RE.test(t) && Number(t) >= 0;
};
export const isPositiveAmount = (v) => {
  const t = text(v).replace(/,/g, "");
  return Boolean(t) && AMOUNT_RE.test(t) && Number(t) > 0;
};
export const isAmountDelta = isAmount;
export const isCode = (v) => CODE_RE.test(text(v));
export const isUsername = (v) => USERNAME_RE.test(text(v));
export const isPassword = (v) => {
  const t = String(v ?? "");
  return t.length >= 6 && t.length <= 128 && !/\s/.test(t);
};
export const isHost = (v) => HOST_RE.test(text(v));
export const isHttpUrl = (v) => HTTP_URL_RE.test(text(v));
export const isPort = (v) => {
  const t = text(v);
  return INT_RE.test(t) && Number(t) >= 1 && Number(t) <= 65535;
};
export const isIntRange = (v, low, high) => {
  const t = text(v);
  return INT_RE.test(t) && Number(t) >= low && Number(t) <= high;
};
export const isDate = (v) => {
  const t = text(v).slice(0, 10);
  if (!DATE_RE.test(t)) return false;
  const [y, m, d] = t.split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d));
  return date.getUTCFullYear() === y && date.getUTCMonth() === m - 1
    && date.getUTCDate() === d;
};
export const isTextWithin = (v, limit) => {
  const t = text(v);
  return t.length <= limit && !/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(t);
};

// Long free-text fields: reject overlong input instead of truncating silently.
export const TEXT_LIMITS = {
  title: 200,
  counterparty: 100,
  name: 100,
  display_name: 50,
  label: 100,
  node_name: 100,
  stage: 60,
  supplement_no: 60,
  contact_person: 50,
  bank_name: 100,
  address: 200,
  signer: 50,
  smtp_user: 100,
  method: 40,
  category: 50,
  description: 500,
  remark: 500,
  note: 500,
  reason: 500,
  comment: 500,
  notify_message: 500,
  keyword: 200,
  importCsv: 1000000,
};

// Field key -> { test, label }. Empty values are always accepted.
export const FIELD_RULES = {
  contact_phone: { test: isPhone, label: "联系电话" },
  company_phone: { test: isPhone, label: "联系电话" },
  phone: { test: isPhone, label: "联系电话" },
  email: { test: isEmail, label: "联系邮箱" },
  company_email: { test: isEmail, label: "电子邮箱" },
  smtp_from: { test: isEmail, label: "发件邮箱" },
  test_recipient: { test: isEmail, label: "测试收件邮箱" },
  reminder_recipients: { test: isEmailList, label: "提醒收件人" },
  notify_emails: { test: isEmailList, label: "外部通知邮箱" },
  tax_no: { test: isCreditCode, label: "统一社会信用代码" },
  company_credit_code: { test: isCreditCode, label: "统一社会信用代码" },
  bank_account: { test: isBankAccount, label: "银行账号" },
  company_bank_account: { test: isBankAccount, label: "银行账号" },
  amount: { test: isNonNegativeAmount, label: "金额" },
  amount_delta: { test: isAmountDelta, label: "金额变动" },
  smtp_port: { test: isPort, label: "SMTP 端口" },
  smtp_host: { test: isHost, label: "SMTP 服务器地址" },
  proxy: { test: isHttpUrl, label: "代理地址" },
  github_proxy: { test: isHttpUrl, label: "GitHub 代理地址" },
  username: { test: isUsername, label: "用户名" },
  to_username: { test: isUsername, label: "转交用户名" },
  manager_username: { test: isUsername, label: "管理人名" },
  password: { test: isPassword, label: "密码" },
  new_password: { test: isPassword, label: "新密码" },
  old_password: { test: isPassword, label: "原密码" },
  confirm_password: { test: isPassword, label: "确认密码" },
  code: { test: isCode, label: "编码" },
  sort_order: { test: (v) => isIntRange(v, 0, 99999), label: "排序号" },
  due_date: { test: isDate, label: "计划日期" },
  paid_date: { test: isDate, label: "收付日期" },
  date_from: { test: isDate, label: "开始日期" },
  date_to: { test: isDate, label: "结束日期" },
};

function ruleMessage(key, label, limits = {}) {
  if (key in limits) return `${label}不能超过 ${limits[key]} 个字符。`;
  if (key === "smtp_port" || key === "sort_order") return `${label}必须是有效数字。`;
  if (key === "password" || key.endsWith("_password"))
    return `${label}长度需为 6–128 位且不能包含空格。`;
  if (key.endsWith("_date") || key.startsWith("date_"))
    return `${label}格式不正确，应为 YYYY-MM-DD。`;
  if (key === "amount")
    return `${label}必须是数字，最多两位小数，且不能为负数。`;
  if (key === "amount_delta") return `${label}必须是数字，最多两位小数。`;
  return `${label}格式不正确。`;
}

/** Return every validation error message for a payload (de-duplicated). */
export function fieldErrors(values, labels = {}, overrides = {}) {
  const limits = { ...TEXT_LIMITS, ...overrides };
  const errors = [];
  const add = (message) => {
    if (message && !errors.includes(message)) errors.push(message);
  };
  for (const [key, rule] of Object.entries(FIELD_RULES)) {
    const raw = values?.[key];
    if (raw === undefined) continue;
    if (Array.isArray(raw)) {
      if (!raw.length) continue;
      if (!(rule.test === isEmailList && rule.test(raw)))
        add(ruleMessage(key, labels[key] || rule.label, limits));
      continue;
    }
    const t = text(raw);
    if (!t) continue;
    if (!rule.test(t)) add(ruleMessage(key, labels[key] || rule.label, limits));
  }
  for (const [key, limit] of Object.entries(limits)) {
    const raw = values?.[key];
    if (raw === undefined) continue;
    const t = text(raw);
    if (t && !isTextWithin(t, limit))
      add(`${labels[key] || key}内容过长或含有非法字符（上限 ${limit} 字符）。`);
  }
  return errors;
}

/** Return the first validation error message, or "". */
export function firstFieldError(values, labels, limits) {
  return fieldErrors(values, labels, limits)[0] || "";
}
