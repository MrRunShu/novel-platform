import { COMMON } from "../labels/base.js";

// 上次打开的时间写成人话。纯函数。detail 为真时今天、昨天后面带几点几分（「昨天 21:40」）
const DAY = 86400000;
const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
const clock = (d) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

export function dateText(iso, now = new Date()) {
  const d = new Date(iso ?? "");
  if (Number.isNaN(d.getTime())) return "";
  return (d.getFullYear() === now.getFullYear() ? "" : `${d.getFullYear()} 年 `) + `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

export function whenText(iso, { now = new Date(), detail = false } = {}) {
  const d = new Date(iso ?? "");
  if (Number.isNaN(d.getTime())) return "";
  const days = Math.round((midnight(now) - midnight(d)) / DAY);
  if (days <= 1) return (days < 1 ? COMMON.today : COMMON.yesterday) + (detail ? ` ${clock(d)}` : "");
  if (days < 7) return `${days} 天前`;
  return days < 14 ? "上周" : dateText(iso, now);
}
