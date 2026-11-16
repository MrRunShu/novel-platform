// 章页和目录、章列表共用的几个小算法。

// "第 2 章　酒过三巡"；标题是全角空格隔开的，没有标题就只有章号（position 是第几章，不是章 id）
export const chapterHeading = (position, title) => (title ? `第 ${position} 章　${title}` : `第 ${position} 章`);

// 正文按空行切成段，每段配上作者（authors 是接口给的 [{text, author}]，可能含标题行）。
// 同一段文字出现多次时按顺序一一对应；对不上的当作者自己写的，和后端"没有记录的段"的规则一致。
export function paragraphsOf(body, authors = null) {
  const pool = new Map();
  for (const a of authors ?? []) pool.set(a.text, [...(pool.get(a.text) ?? []), a.author]);
  return body
    .split(/\n\s*\n/)
    .map((t) => t.trim())
    .filter(Boolean)
    .map((text) => ({ text, author: authors ? (pool.get(text)?.shift() ?? "user") : "ai" }));
}

// 这一章是谁的：partial 未写完；ai 全是 AI 写的；mixed 有人改过；mine 一点 AI 的都不剩。
// 黄色只给 AI（设计草案第 10 条），后三种之外的都不上黄。
export function toneOf(chapter) {
  if (chapter.partial) return "partial";
  const who = new Set((chapter.authors ?? []).map((a) => a.author));
  if (!who.has("user")) return "ai";
  return who.has("ai") ? "mixed" : "mine";
}

export const TONE_LABEL = { ai: "AI 写的", mixed: "AI 写的 · 你改过", mine: "你写的", partial: "写到一半" };
// 章列表一行上的小标签：[文字, 样式]（样式见 .pill-tag--ai / --mine）
export const TONE_TAG = {
  ai: { text: "AI 写的", kind: "ai" },
  mixed: { text: "你改过", kind: "mine" },
  mine: { text: "你写的", kind: "mine" },
  partial: { text: "未写完" },
};
// 正文框和章标签：AI 写的（和写到一半的）是稿纸黄，有人改过就是中性灰
export const isPaperTone = (tone) => tone === "ai" || tone === "partial";
