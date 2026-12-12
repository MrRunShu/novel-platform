import { CHAPTER_STATUS, TONE_LABEL, chapterHeading, isPaperTone, paragraphsOf, toneOf, verdictOf } from "./chapterInfo.js";
import { formatNumber, wordCount } from "./format.js";
import { placeMarks, toCodePoint } from "./lines/markSegments.js";

// 章页（ChapterView）要的 props。base 是两种章共有的几项（小字、依据、目标字数、引用、busy）。

// 正在写的那一章：准备中显示清单，写作中显示逐段长出来的正文，不能编辑
export function liveChapterProps(base, position, { phase, title, text, steps, stepIndex }) {
  return {
    ...base,
    heading: chapterHeading(position, title),
    status: phase === "prepare" ? { text: "准备中", kind: "idle" } : { text: `AI 正在写 · ${formatNumber(wordCount(text))} 字`, kind: "ai" },
    steps: phase === "prepare" ? { list: steps, index: stepIndex } : null,
    paragraphs: paragraphsOf(text),
    live: true,
    save: async () => {},
  };
}

// 已存的一章：busy（另一次写章进行中）时不能改；写到一半的章给"接着写"栏。
// rename(新章名) 只给写完且没在写章的章用，其余章页不给改名入口；
// loadLines() 读书里的线，loadSeeds() 读已埋没收的伏笔（「收了什么」选一笔伏笔时用），addMark({line_id, note, plants, closes, text, start, end}) 新建记录（位置换成码点再发）、removeMark(记录 id, 线 id) 删标记：只给写完的章；
// proposals 是这一章待确认东西的接口路径（章页下方的"待确认"条）；marks 是接口给的线的标记；setRange(记录 id, 起点, 终点) 存改过的范围，位置是码点（后端的口径），goLine(线 id) 去线库
export function savedChapterProps(base, chapter, { busy, save, rename, marks = [], setRange, goLine, loadLines, loadSeeds, addMark, removeMark, proposals = "", retryUpdate = "" }) {
  const tone = toneOf(chapter);
  const partial = chapter.status === CHAPTER_STATUS.PARTIAL;
  const { placed, stale } = placeMarks(chapter.body, marks);
  const verdict = verdictOf(chapter.check);
  return {
    ...base,
    chapterId: chapter.id,
    heading: chapterHeading(chapter.position, chapter.title),
    title: chapter.title,
    rename: chapter.status === CHAPTER_STATUS.DONE && !busy ? rename : null,
    status: {
      text: `${TONE_LABEL[tone]} · ${formatNumber(wordCount(chapter.body))} 字`,
      kind: tone === "ai" ? "ai" : tone === "partial" ? "idle" : "plain",
    },
    paragraphs: paragraphsOf(chapter.body, chapter.authors),
    paper: isPaperTone(tone),
    editable: chapter.status === CHAPTER_STATUS.DONE && !busy,
    raw: chapter.body,
    save,
    marks: placed,
    staleMarks: stale,
    onRange: (recordId, start, end) => setRange(recordId, toCodePoint(chapter.body, start), toCodePoint(chapter.body, end)),
    goLine,
    loadLines,
    loadSeeds,
    onMark: chapter.status === CHAPTER_STATUS.DONE ? (m) => addMark({ ...m, start: toCodePoint(chapter.body, m.start), end: toCodePoint(chapter.body, m.end) }) : null,
    onUnmark: chapter.status === CHAPTER_STATUS.DONE ? removeMark : null,
    proposals,
    // 写完后更新失败只在写完的章上显示；retryUpdate 是重试的接口路径
    updateError: chapter.status === CHAPTER_STATUS.DONE ? (chapter.update_error ?? "") : "",
    retryUpdate,
    offEnd: verdict?.kind === "warn" ? { note: verdict.note } : null,
    broken: partial ? { words: formatNumber(wordCount(chapter.body)) } : null,
  };
}
