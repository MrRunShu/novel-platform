import { VOLUME_SHELF } from "./labels.js";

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

// 卷的顺序号（接口的 position，从 1 起）15 → "第十五卷"；卷 id 是随机串，不能用来算
export const volumeLabel = (position) => `第${chineseNumber(position)}卷`;

// 卷在界面上的名字：起了名用名字，没起名就是"第N卷"
export const volumeTitle = (volume) => volume.name || volumeLabel(volume.position);

// 新增一卷前的确认说明（总览书架和整卷页目录共用）；volumes 是现有各卷，按 position 找最后一卷
export const addVolumeMessage = (volumes) => {
  if (!volumes.length) return VOLUME_SHELF.addFirstMessage;
  const n = Math.max(0, ...volumes.map((v) => v.position));
  return `会在${volumeLabel(n)}之后新增${volumeLabel(n + 1)}。`;
};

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
