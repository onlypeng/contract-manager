/** Format validators mirroring app/validators.py (characteristic fields only). */

const PHONE_RE = /^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}(?:-\d{1,6})?)$/;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const CREDIT_CODE_RE = /^[0-9A-HJ-NPQRTUWXY]{18}$/;
const BANK_ACCOUNT_RE = /^\d[\d ]{6,24}\d$/;
const AMOUNT_RE = /^-?\d+(?:\.\d{1,2})?$/;

export const isPhone = (v) => PHONE_RE.test(String(v ?? "").trim());
export const isEmail = (v) => EMAIL_RE.test(String(v ?? "").trim());
export const isCreditCode = (v) =>
  CREDIT_CODE_RE.test(String(v ?? "").trim().toUpperCase().replace(/\s/g, ""));
export const isBankAccount = (v) =>
  BANK_ACCOUNT_RE.test(String(v ?? "").trim().replace(/\s/g, ""));
export const isAmount = (v) => {
  const text = String(v ?? "").trim().replace(/,/g, "");
  return Boolean(text) && AMOUNT_RE.test(text);
};
export const isNonNegativeAmount = (v) => {
  const text = String(v ?? "").trim().replace(/,/g, "");
  return !text || (AMOUNT_RE.test(text) && Number(text) >= 0);
};

// Field key -> { test, label }. Empty values are always accepted.
export const FIELD_RULES = {
  contact_phone: { test: isPhone, label: "联系电话" },
  company_phone: { test: isPhone, label: "联系电话" },
  email: { test: isEmail, label: "联系邮箱" },
  company_email: { test: isEmail, label: "电子邮箱" },
  tax_no: { test: isCreditCode, label: "统一社会信用代码" },
  company_credit_code: { test: isCreditCode, label: "统一社会信用代码" },
  bank_account: { test: isBankAccount, label: "银行账号" },
  company_bank_account: { test: isBankAccount, label: "银行账号" },
};

/** Return the first validation error message, or "". */
export function firstFieldError(values) {
  for (const [key, rule] of Object.entries(FIELD_RULES)) {
    const raw = values?.[key];
    if (raw === undefined) continue;
    const text = String(raw ?? "").trim();
    if (!text) continue;
    if (!rule.test(text)) return `${rule.label}格式不正确。`;
  }
  return "";
}
