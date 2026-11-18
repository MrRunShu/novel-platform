import { CHAPTER_STATUS, TONE_LABEL, chapterHeading, isPaperTone, paragraphsOf, toneOf } from "./chapterInfo.js";
import { formatNumber, wordCount } from "./format.js";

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

// 已存的一章：readonly（卡已完成）和 busy（另一次写章进行中）时不能改；写到一半的章给"接着写"栏
export function savedChapterProps(base, chapter, { readonly, busy, save }) {
  const tone = toneOf(chapter);
  const partial = chapter.status === CHAPTER_STATUS.PARTIAL;
  return {
    ...base,
    heading: chapterHeading(chapter.position, chapter.title),
    status: {
      text: `${TONE_LABEL[tone]} · ${formatNumber(wordCount(chapter.body))} 字`,
      kind: tone === "ai" ? "ai" : tone === "partial" ? "idle" : "plain",
    },
    paragraphs: paragraphsOf(chapter.body, chapter.authors),
    paper: isPaperTone(tone),
    editable: !readonly && chapter.status === CHAPTER_STATUS.DONE && !busy,
    raw: chapter.body,
    save,
    broken: partial ? { words: formatNumber(wordCount(chapter.body)), canWrite: !readonly } : null,
  };
}
