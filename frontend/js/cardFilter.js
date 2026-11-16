import { dateOnly } from "./format.js";
import { STATUS } from "./status.js";

const RECENT_DAYS = 3;

// 故事卡列表的筛选规则。同一组里的条件是"或"（施工中 + 已完成 = 两种都要看），不同组之间是"且"。
// group 相同才会"或"；单独成组的条件就是"且"。
export const FILTERS = {
  wip: { group: "status", test: (c) => c.status === STATUS.WIP },
  done: { group: "status", test: (c) => c.status === STATUS.DONE },
  ai: { group: "source", test: (c) => c.source === "ai" },
  auto: { group: "source", test: (c) => c.source === "auto" },
  news: { group: "news", test: (c) => c.has_new },
  recent: { group: "recent", test: (c, since) => c.created >= since },
  mine: { group: "mine", test: (c) => c.source === "self" },
};

export const SOURCE_TEXT = { ai: "AI 建议", auto: "AI 自动创建" }; // 自己写的不标
export const RECENT_LABEL = `最近 ${RECENT_DAYS} 天创建的`;

// active 是被打开的筛选名；query 按标题和预览搜；newestFirst 按创建日期排（没有日期的算最旧）
export function applyFilters(cards, { active, query, newestFirst, now = new Date() }) {
  const since = dateOnly(new Date(now.getTime() - RECENT_DAYS * 86400000));
  const byGroup = {};
  for (const name of active) (byGroup[FILTERS[name].group] ??= []).push(name);
  const q = query.trim().toLowerCase();
  const kept = cards.filter(
    (c) =>
      Object.values(byGroup).every((names) => names.some((n) => FILTERS[n].test(c, since))) &&
      (!q || `${c.title}\n${c.preview}`.toLowerCase().includes(q)),
  );
  const byDate = (a, b) => (a.created < b.created ? -1 : a.created > b.created ? 1 : 0);
  return kept.sort((a, b) => (newestFirst ? byDate(b, a) : byDate(a, b)));
}

export const countBy = (cards, name) => cards.filter((c) => FILTERS[name].test(c)).length;
