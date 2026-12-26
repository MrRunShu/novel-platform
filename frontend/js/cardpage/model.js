import { COMMON, circled } from "../labels/base.js";
import { stepNumber } from "../route/layout.js";
import { INBOX } from "./labels.js";

// 故事卡页用的纯函数：把后端给的阶段卡、步、章拼成页面要的样子。不碰页面，node 里能直接测。

// [3,4,5] → { from: 3, to: 5 }；空 → null
export const span = (numbers) => (numbers.length ? { from: Math.min(...numbers), to: Math.max(...numbers) } : null);

// 一步对应哪几章（按章号排）
export function chaptersOfStep(stepId, chapters) {
  return chapters.filter((c) => (c.stepIds || []).includes(stepId)).sort((a, b) => a.no - b.no);
}

// 把阶段卡、步、章拼到一起，一张阶段卡一项：
// { stage, no, label（①）, steps: [{ step, no }], stepSpan, chapters, chapterSpan, writtenSteps, current }
// 一章放在它第一步所在的那张阶段卡里；current = 下一章要写的那一张
export function stageViews(stages, steps, chapters) {
  const noOf = new Map(steps.map((s, i) => [s.id, stepNumber(steps, i)]));
  const stageOfStep = new Map(steps.map((s) => [s.id, s.stageId]));
  const order = new Map(steps.map((s, i) => [s.id, i]));
  const firstStep = (c) => [...(c.stepIds || [])].sort((a, b) => order.get(a) - order.get(b))[0];
  const next = nextChapter(chapters);
  return stages.map((stage, i) => {
    const own = steps.filter((s) => s.stageId === stage.id).map((step) => ({ step, no: noOf.get(step.id) }));
    const chaps = chapters.filter((c) => stageOfStep.get(firstStep(c)) === stage.id).sort((a, b) => a.no - b.no);
    return {
      stage,
      no: i + 1,
      label: circled(i + 1),
      steps: own,
      stepSpan: span(own.map((s) => s.no)),
      chapters: chaps,
      chapterSpan: span(chaps.map((c) => c.no)),
      writtenSteps: own.filter((s) => s.step.written === true).length,
      current: !!next && chaps.some((c) => c.id === next.id),
    };
  });
}

// 下一章要写的：第一章没写完的
export const nextChapter = (chapters) => [...chapters].sort((a, b) => a.no - b.no).find((c) => c.status !== "done") || null;

// 章列表：写完 3 章以上时，前面写完的折成一行，只留最后一章写完的
// → { folded: [折起来的章], rows: [照常列出的章] }
export function foldChapters(chapters) {
  const sorted = [...chapters].sort((a, b) => a.no - b.no);
  const firstOpen = sorted.findIndex((c) => c.status !== "done");
  const doneAhead = firstOpen < 0 ? sorted.length : firstOpen;
  if (doneAhead < 3) return { folded: [], rows: sorted };
  return { folded: sorted.slice(0, doneAhead - 1), rows: sorted.slice(doneAhead - 1) };
}

// 展开一张阶段卡时左栏怎么排：一块 = 几个章头 + 它们下面的步。
// 一章有几步，就在这一章下面排几步；一步跨几章，几个章头连着排，下面共用这一步。还没分章的步自成一块，没有章头。
// items: [{ step, no }]（这张阶段卡的步） → [{ heads: [章], steps: [{ step, no, chapters }] }]
export function chapterBlocks(items, chapters) {
  const blocks = [];
  const shown = new Set();
  for (const item of items) {
    const own = chaptersOfStep(item.step.id, chapters);
    const fresh = own.filter((c) => !shown.has(c.id));
    const last = blocks[blocks.length - 1];
    const joins = last && !fresh.length && (own.length > 0 || !last.heads.length);
    const block = joins ? last : { heads: fresh, steps: [] };
    if (!joins) blocks.push(block);
    fresh.forEach((c) => shown.add(c.id));
    block.steps.push({ ...item, chapters: own });
  }
  return blocks;
}

// 一张阶段卡在那一排里占多宽（步多的略宽）
export const tileGrow = (stepCount) => Math.max(1, Math.min(1.4, 0.8 + stepCount * 0.1));

// 调整范围：最多能调到哪。第一张的开头、最后一张的结尾不能动；不能把相邻的一张整张吞掉。
// views 是 stageViews 的结果，index 是正在调的那一张
export function rangeLimits(views, index) {
  const own = views[index].stepSpan;
  const prev = views[index - 1]?.stepSpan;
  const next = views[index + 1]?.stepSpan;
  return {
    minFirst: prev ? prev.from + 1 : own.from,
    maxLast: next ? next.to - 1 : own.to,
    fixedStart: !prev,
    fixedEnd: !next,
  };
}

// 调整范围：和原来比，纳入了哪几步、移出了哪几步
export function rangeChange(original, first, last) {
  const list = (from, to) => (from <= to ? { from, to } : null);
  return {
    takenIn: [list(first, original.from - 1), list(original.to + 1, last)].filter(Boolean),
    movedOut: [list(original.from, first - 1), list(last + 1, original.to)].filter(Boolean),
  };
}

// 一段话的第一句（阶段卡上只露第一句）
export const firstSentence = (text) => ((text || "").trim().match(/^[^。！？!?\n]*[。！？!?]?/) || [""])[0];

// 正文拆成段：空一行是一段，和后端的分法一样（改一段、写意见都说「第几段」）
export const paragraphs = (text) => (text || "").split(/\r?\n\r?\n/).map((p) => p.trim()).filter(Boolean);

// 待处理的一条右边给哪几个按钮。回答和聊天里那张卡用同一套 key；"open" 不是回答：要细看、要填的去聊天里展开那张卡
function inboxButtons({ type, yes, no, more = [] }) {
  if (type === "error") return [{ key: "yes", text: yes || COMMON.resume, primary: true }, ...more, ...(no ? [{ key: "no", text: no }] : [])];
  if (type === "proposal" || type === "batch") return [{ key: "yes", text: yes || COMMON.adopt, primary: true }, ...more, { key: "no", text: no || COMMON.ignore }];
  return [{ key: "open", text: type === "question" ? INBOX.choose : COMMON.see, primary: true }];
}

// 待处理（和聊天的 cards 同一份）→ 一行一样：批量的一条展开成一样一行，优化建议排最后。
// → [{ rowId, id, kind, title, sub, points（说明拆成的几行，见 book/inbox.js）, link, buttons, discuss（能不能「在对话中讨论」）, pick（批量里的哪一样；不是批量就没有） }]
export function inboxRows(items) {
  return items
    .flatMap((item) => {
      const row = { id: item.id, kind: item.kind, buttons: inboxButtons(item), discuss: item.type === "proposal" || item.type === "batch" };
      if (item.type !== "batch") return [{ ...row, rowId: item.id, title: item.title || item.body, sub: item.title && !item.points ? item.body : "", points: item.points, link: item.link }];
      return item.groups.flatMap((g) => g.items.map((it) => ({ ...row, rowId: `${item.id}:${it.id}`, title: it.name, sub: [INBOX.group[g.kind], it.text].filter(Boolean).join(" · "), link: it.link, pick: it.id })));
    })
    .sort((a, b) => (a.kind === "tip") - (b.kind === "tip"));
}

// 「待处理 N 件」：优化建议不算
export const todoCount = (items) => inboxRows(items).filter((r) => r.kind !== "tip").length;

// 调整走向：从哪一步改、能接回哪几步、会重推几步、其中几步已经写成章
export function redoPlan(steps, fromStepId, toStepId) {
  const from = steps.findIndex((s) => s.id === fromStepId);
  const candidates = steps.slice(from + 1).map((s) => s.id);
  const to = toStepId ? steps.findIndex((s) => s.id === toStepId) : steps.length;
  const redone = steps.slice(from + 1, to);
  return { candidates, redoCount: redone.length, writtenCount: redone.filter((s) => s.written === true).length };
}
