import { LABELS } from "./labels.js";
// 章页和目录、章列表共用的几个小算法。

// "第 2 章　酒过三巡"；标题是全角空格隔开的，没有标题就只有章号（position 是第几章，不是章 id）
export const chapterHeading = (position, title) => (title ? `第 ${position} 章　${title}` : `第 ${position} 章`);

// 章名最长 30 个字（按字算，不是字节；[...s] 把一个字当一个，emoji 不会被算成两个）。返回不合格的原因，合格是空串；改名在输入处检查一次
export const CHAPTER_TITLE_MAX = 30;
export function chapterTitleProblem(title) {
  if (!title) return "章名不能为空";
  if ([...title].length > CHAPTER_TITLE_MAX) return `章名最多 ${CHAPTER_TITLE_MAX} 个字`;
  return "";
}

// 正文按空行切成段，每段配上作者（authors 是接口给的 [{text, author}]，不含章文本开头的标题行）。
// 同一段文字出现多次时按顺序一一对应；对不上的当作者自己写的，和后端"没有记录的段"的规则一致。
// offset 是这一段（去掉首尾空白后）在 body 原串里的起点：线的标记按它换算成段内位置，所以段的切法必须和这里一致。
export function paragraphsOf(body, authors = null) {
  const pool = new Map();
  for (const a of authors ?? []) pool.set(a.text, [...(pool.get(a.text) ?? []), a.author]);
  const gaps = [...body.matchAll(/\n\s*\n/g)];
  let from = 0;
  const pieces = [...gaps, { index: body.length, 0: "" }].map((gap) => {
    const raw = body.slice(from, gap.index);
    const lead = raw.length - raw.trimStart().length;
    const piece = { text: raw.trim(), offset: from + lead };
    from = gap.index + gap[0].length;
    return piece;
  });
  return pieces.filter((p) => p.text).map((p) => ({ ...p, author: authors ? (pool.get(p.text)?.shift() ?? "user") : "ai" }));
}

// 一章的状态（后端给的 status，只信它）：planned 待写（只有计划、没有正文）、partial 写到一半、done 写完
export const CHAPTER_STATUS = { PLANNED: "planned", PARTIAL: "partial", DONE: "done" };
// 一张卡最多几章：和后端 plan.MAX_CHAPTERS 一致，只用来在满了的时候不再给"＋ 加一章"
export const MAX_CHAPTERS = 20;

// 一张卡的章数统计：已写 = 写完的章（done），写到一半的（partial）另算、不计入已写；total 含待写章。聚焦页顶和卡页概况都用它
export function chapterTally(chapters) {
  const count = (status) => chapters.filter((c) => c.status === status).length;
  return { total: chapters.length, done: count(CHAPTER_STATUS.DONE), partial: count(CHAPTER_STATUS.PARTIAL) };
}

// 这一章是谁的：planned 待写；partial 未写完；ai 全是 AI 写的；mixed 有人改过；mine 一点 AI 的都不剩。
// 黄色只给 AI（设计草案第 10 条），后三种之外的都不上黄。
export function toneOf(chapter) {
  if (chapter.status === CHAPTER_STATUS.PLANNED) return "planned";
  if (chapter.status === CHAPTER_STATUS.PARTIAL) return "partial";
  const who = new Set((chapter.authors ?? []).map((a) => a.author));
  if (!who.has("user")) return "ai";
  return who.has("ai") ? "mixed" : "mine";
}

export const TONE_LABEL = { ai: "AI 写的", mixed: "AI 写的 · 你改过", mine: "你写的", partial: "写到一半", planned: "待写" };
// 章列表一行上的小标签：[文字, 样式]（样式见 .pill-tag--ai / --mine）
export const TONE_TAG = {
  ai: { text: "AI 写的", kind: "ai" },
  mixed: { text: "你改过", kind: "mine" },
  mine: { text: "你写的", kind: "mine" },
  partial: { text: "未写完" },
  planned: { text: "待写" },
};
// 正文框和章标签：AI 写的（和写到一半的）是稿纸黄，有人改过就是中性灰
export const isPaperTone = (tone) => tone === "ai" || tone === "partial";

// 下一个要写的章：第一个还没写完（待写或写到一半）的；和后端 plan.next_to_write 一致
export const nextToWrite = (chapters) => chapters.find((c) => c.status !== CHAPTER_STATUS.DONE) ?? null;

// 一章的检测结果（章的 check）：{kind: ok | warn, text, note} 或 null。✓ / ⚠ 只是显示，不阻断；reached 为 null（检测关了、调用失败）不说。
// ⚠ 用画布的偏离色（中性灰），不用黄：黄色只给 AI 在写
export function verdictOf(check) {
  if (check?.reached === true) return { kind: "ok", text: LABELS.focus.reached, note: check.note ?? "" };
  if (check?.reached === false) return { kind: "warn", text: LABELS.focus.off, note: check.note ?? "" };
  return null;
}

// 页顶检测行：写完的章里 N 章达成、M 章偏离，另有不发清单命中的条数；没有任何结果返回空串
export function checkTally(chapters) {
  const done = chapters.filter((c) => c.status === CHAPTER_STATUS.DONE);
  const kinds = done.map((c) => verdictOf(c.check)?.kind);
  const overstep = done.reduce((n, c) => n + (c.check?.withheld_hits?.length ?? 0), 0);
  const parts = [LABELS.focus.tally(kinds.filter((k) => k === "ok").length, kinds.filter((k) => k === "warn").length)];
  if (overstep) parts.push(LABELS.focus.oversteps(overstep));
  return parts.filter(Boolean).join(" · ");
}

// 写完的章里不发清单命中的名字（"可能越界"）
export const oversteps = (check) => (check?.withheld_hits ?? []).map((h) => h.name);
