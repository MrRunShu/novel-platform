// 正文页的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。
import { COMMON } from "../labels/base.js";

export const READ = {
  toc: "目录",
  closeToc: "收起目录",
  sizes: "字号",
  size: ["小号字", "中号字", "大号字"],
  sizeMark: "字",
  night: "夜间",
  edit: "编辑本章",
  export: "导出 txt",
  exportMissing: (ranges) => `${ranges.map((range) => COMMON.chapters(...range)).join("、")}未写，导出的文件不含这些章节。`,
  exportOpen: "部分故事卡未写完，导出的文件只含已写的章节。",
  exporting: "正在导出…",
  empty: "暂无已写章节",
  prev: "‹ 上一章",
  next: "下一章 ›",
  end: "已是最后一章",
  first: "回到开头 ›",
  place: (text) => `当前位置：${text}`,
  keys: "可用 ← → 翻页",
  turn: "翻章",
  volume: "卷",
  unwritten: "未写",
  gap: "本章未写",
  gaps: "以下章节未写",
  blankChapter: "本章暂无内容",
};

// 一章的编号：有全书章号写「第 15 章」；没有的写卡里的第几章，外面带上卡名
export const chapterNo = (chapter) => COMMON.chapter(chapter.no ?? chapter.card_no);
export const cardName = (card) => card.name || card.premise || READ.unwritten;

// 一页叫什么。withNo：章名前面带编号；没起名的章只有编号
export function pageTitle(page) {
  if (page.kind === "gap") {
    if (page.from === null) return READ.unwritten;
    return `${page.to === null ? `第 ${page.from} 章起` : COMMON.chapters(page.from, page.to)} · ${READ.unwritten}`;
  }
  return chapterNo(page.chapter) + (page.chapter.title ? `　${page.chapter.title}` : "");
}

export const gapNumber = (page) => (page.from === null ? "" : page.to === page.from ? String(page.from) : `${page.from} ~ ${page.to ?? ""}`);
export const gapText = (page) => (page.from === null ? READ.unwritten : page.to === page.from ? READ.gap : READ.gaps);

export const progressText = ({ written, planned }) => {
  if (!written) return READ.unwritten;
  if (planned === null) return `${written} 章 · 进行中`;
  return planned === written ? `${written} 章` : `${written}／${planned}`;
};

export const CHANGE = {
  title: "记为变化",
  who: "变化的人物",
  search: "搜索人物",
  noPeople: "暂无人物。请先在世界观页添加。",
  field: "变化的项目",
  fields: { ability: "能力", state: "状态", resource: "资源", relation: "关系", identity: "身份" },
  item: { ability: "哪项能力", state: "状态的性质", resource: "哪项资源", relation: "与谁的关系" },
  fresh: "新的一项",
  with: (name) => `和${name}`,
  value: "变化后的内容",
  done: (name, field, value, no) => `已记入「${name}」的${field}：${value}，自${no}起`,
};
