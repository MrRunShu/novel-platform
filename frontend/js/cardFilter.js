import { dateOnly } from "./format.js";

const RECENT_DAYS = 3;

// 故事卡列表的标签：一份配置，"标签"小框、已选胶囊、筛选都从它来。
// 同一组里的标签是"或"（施工中 + 已并入正文 = 两种都要看），不同组之间是"且"。
// 进度（还没开始／施工中／已并入正文）由后端的 progress 给，这里不再自己算。
export const GROUPS = [
  { key: "progress", label: "进度" },
  { key: "source", label: "来源" },
  { key: "position", label: "位置" },
  { key: "other", label: "其他" },
];

export const FILTERS = {
  not_started: { group: "progress", label: "还没开始", test: (c) => c.progress === "not_started" },
  working: { group: "progress", label: "施工中", test: (c) => c.progress === "working" },
  done: { group: "progress", label: "已并入正文", test: (c) => c.progress === "done" },
  self: { group: "source", label: "自己建", test: (c) => c.source === "self" },
  ai: { group: "source", label: "AI 创建", test: (c) => c.source === "ai" },
  start: { group: "position", label: "开头", test: (c) => c.position === "开头" },
  middle: { group: "position", label: "卷中部", test: (c) => c.position === "卷中部" },
  end: { group: "position", label: "卷末尾", test: (c) => c.position === "卷末尾" },
  news: { group: "other", label: "有新章", test: (c) => c.has_new },
  recent: { group: "other", label: `最近 ${RECENT_DAYS} 天`, test: (c, since) => c.created >= since },
};

// 标签小框里的分组：[{key, label, tags: [{name, label}]}]，tags 按配置里的先后
export const TAG_GROUPS = GROUPS.map((g) => ({
  ...g,
  tags: Object.entries(FILTERS)
    .filter(([, f]) => f.group === g.key)
    .map(([name, f]) => ({ name, label: f.label })),
}));

const sinceOf = (now) => dateOnly(new Date(now.getTime() - RECENT_DAYS * 86400000));

// active 是被打开的标签名；query 按标题和预览搜；newestFirst 按创建日期排（没有日期的算最旧）
export function applyFilters(cards, { active, query, newestFirst, now = new Date() }) {
  const since = sinceOf(now);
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

// 标签后面的数量：这一卷里符合这个标签的卡数
export const countBy = (cards, name, now = new Date()) => cards.filter((c) => FILTERS[name].test(c, sinceOf(now))).length;
