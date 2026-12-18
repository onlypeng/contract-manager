/**
 * 金额转中文大写（与后端 app/money_text.py 保持完全一致的规则）。
 * 用于创建合同页模板「系统自动变量」的实时预览（合同金额大写），
 * 后端保存/渲染模板时仍以 Python 端结果为准。
 */
const CN_DIGITS = "零壹贰叁肆伍陆柒捌玖";
const CN_UNITS = ["", "拾", "佰", "仟"];
const CN_SECTIONS = ["", "万", "亿", "万亿", "亿亿"];

function sectionToChinese(section) {
  let result = "";
  let zeroPending = false;
  for (let pos = 3; pos >= 0; pos--) {
    const digit = Math.floor(section / 10 ** pos) % 10;
    if (digit === 0) {
      if (result) zeroPending = true;
      continue;
    }
    if (zeroPending) {
      result += "零";
      zeroPending = false;
    }
    result += CN_DIGITS[digit] + CN_UNITS[pos];
  }
  return result;
}

function integerToChinese(value) {
  if (value === 0n) return "零";
  const groups = [];
  let n = value;
  while (n > 0n) {
    groups.push(Number(n % 10000n));
    n /= 10000n;
  }
  const parts = [];
  let needZero = false;
  for (let index = groups.length - 1; index >= 0; index--) {
    const group = groups[index];
    if (group === 0) {
      if (parts.length) needZero = true;
      continue;
    }
    const text = sectionToChinese(group);
    if (parts.length && (needZero || group < 1000)) parts.push("零");
    const unit = index < CN_SECTIONS.length ? CN_SECTIONS[index] : CN_SECTIONS[CN_SECTIONS.length - 1];
    parts.push(text + unit);
    needZero = false;
  }
  return parts.join("");
}

export function amountToChinese(value) {
  if (value === null || value === undefined) return "";
  let text = String(value).trim().replace(/[,，\s]/g, "");
  if (text.startsWith("¥") || text.startsWith("￥")) text = text.slice(1);
  if (!text) return "";
  let negative = false;
  if (text.startsWith("-")) {
    negative = true;
    text = text.slice(1);
  } else if (text.startsWith("+")) {
    text = text.slice(1);
  }
  if (!/^\d+(\.\d+)?$/.test(text)) return "";

  const [intRaw, fracRaw = ""] = text.split(".");
  const frac3 = (fracRaw + "000").slice(0, 3);
  let cents = BigInt(intRaw || "0") * 100n + BigInt(frac3.slice(0, 2) || "0");
  if (Number(frac3[2] || "0") >= 5) cents += 1n;
  if (cents === 0n) return (negative ? "负" : "") + "零元整";

  const integerPart = cents / 100n;
  const jiao = Number((cents / 10n) % 10n);
  const fen = Number(cents % 10n);

  const parts = [integerToChinese(integerPart) + "元"];
  if (jiao === 0 && fen === 0) {
    parts.push("整");
  } else {
    if (jiao > 0) parts.push(CN_DIGITS[jiao] + "角");
    else parts.push("零");
    if (fen > 0) parts.push(CN_DIGITS[fen] + "分");
    else parts.push("整");
  }
  return (negative ? "负" : "") + parts.join("");
}
