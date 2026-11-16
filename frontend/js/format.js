const pad = (n) => String(n).padStart(2, "0");
const hhmm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const sameDay = (a, b) => a.toDateString() === b.toDateString();

// "昨天 21:40" 这种写法，跟画布一致；更早的显示月日
export function relativeTime(iso, now = new Date()) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  if (sameDay(d, now)) return `今天 ${hhmm(d)}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(d, yesterday)) return `昨天 ${hhmm(d)}`;
  return `${d.getMonth() + 1}月${d.getDate()}日 ${hhmm(d)}`;
}

export function dateOnly(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// 字数：不数空白（换行、缩进不是字）
export const wordCount = (text) => text.replace(/\s/g, "").length;

// 千分位
export const formatNumber = (n) => Number(n).toLocaleString("en-US");

const DIGITS = "零一二三四五六七八九";
// 1~99 的中文数字："十八"、"二十一"；超出范围退回阿拉伯数字
function chineseNumber(n) {
  if (!Number.isInteger(n) || n < 1 || n > 99) return String(n);
  if (n < 10) return DIGITS[n];
  const tens = Math.floor(n / 10);
  const ones = n % 10;
  return (tens > 1 ? DIGITS[tens] : "") + "十" + (ones ? DIGITS[ones] : "");
}

// 卷号 "18" → "第十八卷"
export const volumeLabel = (id) => `第${chineseNumber(Number(id))}卷`;

// 去掉标题行和 Markdown 记号后的第一行文字，做摘要和引用片段
function firstLine(text) {
  const line = text.split("\n").find((l) => l.trim() && !/^\s*#/.test(l)) ?? "";
  return line.replace(/^\s*(?:[-+*]|\d+\.)\s+/, "").replace(/[*_`>]/g, "").trim();
}

export function firstSentence(text) {
  return firstLine(text).match(/^[^。！？!?]*[。！？!?]?/)[0];
}

export function snippet(text, max = 18) {
  const line = firstLine(text);
  return line.length > max ? `${line.slice(0, max)}……` : line;
}
