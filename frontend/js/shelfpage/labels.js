// 书架页的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。
import { COMMON } from "../labels/base.js";
import { dateText } from "../ui/when.js";

export const SHELF = {
  title: "书架",
  total: (n) => `共 ${n} 本`,
  add: "＋ 新建小说",
  lead: "接着写",
  resume: "继续创作",
  at: (where) => `写到：${where}`,
  world: "还在定世界观",
  unwritten: "未写",
  chapter: "章",
  columns: { name: "书", progress: "进度", chapters: "章数", opened: "上次打开" },
  search: "搜索书名",
  filter: "筛选",
  filters: { all: "全部", writing: "进行中", blank: "未写" },
  sort: "切换排序",
  sorts: { opened: "排序：上次打开", name: "排序：书名", chapters: "排序：章数" },
  view: "卡片和列表",
  views: { grid: "卡片", list: "列表" },
  clear: "清除搜索和筛选",
  more: "改名、删除",
  removeTitle: (name) => `删除「${name}」？`,
  removeGone: (chapters) => (chapters ? `这本书的世界观、故事卡和卷、故事线，以及已写的 ${chapters} 章正文` : "这本书的世界观、故事卡和卷、故事线"),
};

// 没起名的书不止一本时，靠建书的日子分开
export const bookName = (book, books) => {
  if (book.name) return book.name;
  const date = books.filter((b) => !b.name).length > 1 ? dateText(book.created) : "";
  return date ? `${COMMON.unnamed} · ${date}` : COMMON.unnamed;
};

// 写到哪：full 带章名（头条那一句）
export function whereText({ where }, full = false) {
  if (!where) return SHELF.world;
  const chapter = where.chapter_no ? COMMON.chapter(where.chapter_no) + (full && where.chapter_title ? `「${where.chapter_title}」` : "") : "";
  return [where.card, chapter].filter(Boolean).join(" · ") || SHELF.unwritten;
}
