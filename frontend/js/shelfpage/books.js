// 书架上的书怎么排、怎么筛。纯函数。
// book：{ id, name, created, last_opened, where: { card, chapter_no, chapter_title } | null, chapters, broken: { reason } | null }
// broken 是打不开的书（太旧、文件坏了）：照样在列，不能进；没有章数，排序时放最后，只在「全部」里出现。

export const MANY = 8; // 多于这么多本才出现搜索、筛选、排序、卡片和列表

const time = (iso) => new Date(iso ?? 0).getTime() || 0;
const ORDER = {
  opened: (a, b) => time(b.last_opened || b.created) - time(a.last_opened || a.created),
  name: (a, b) => Number(!a.name) - Number(!b.name) || (a.name || "").localeCompare(b.name || "", "zh-CN"),
  chapters: (a, b) => (b.chapters || 0) - (a.chapters || 0),
};
export const SORTS = Object.keys(ORDER);

export function shownBooks(books, { query = "", filter = "all", sort = "opened" } = {}) {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return books
    .filter((b) => words.every((w) => (b.name || "").toLowerCase().includes(w)))
    .filter((b) => filter === "all" || (!b.broken && (filter === "blank") === !b.chapters))
    .sort((a, b) => Number(!!a.broken) - Number(!!b.broken) || ORDER[sort](a, b));
}

// 头条「接着写」那一本：能打开的里面上次打开最近的
export const latestBook = (books) => shownBooks(books).find((b) => !b.broken) || null;
