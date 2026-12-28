// 后端给的路线图（GET /cards/{卡}/route）→ 新路线图要画的故事：几张阶段卡、每张里的一章一章、挂在章上的插曲、接下来要定的那一章。
// 全是纯函数。画的那几个文件只认这里的样子，不认后端的格子。

// 插曲的六种：后端存中文，key 是样式里的记号和颜色
export const KIND_KEYS = { 成长: "grow", 关系: "bond", 麻烦: "mess", 见闻: "see", 日常: "daily", 他人视角: "away" };
export const OTHERS_VIEW = "他人视角";
const SLOW = "舒缓";

export const cut = (text, n) => (Array.from(text).length > n ? Array.from(text).slice(0, n - 1).join("") + "…" : text);
const unstop = (text) => text.replace(/[。\s]+$/, "");
const isPerson = (x) => x.ref.startsWith("person:");
// 一件事算不算插曲：后端把一章的头一件都记成主要的，可他只挑了一条插曲来写时，那一件本身就是插曲
const isAside = (s) => s.aside || (s.kinds.length > 0 && !s.advance && !s.turning);
const uniqueRefs = (list) => [...new Map(list.map((x) => [x.ref, x])).values()];

function toAside(step, chapter, seen) {
  const named = chapter.people.filter((p) => step.event.includes(p.name));
  const own = new Set(step.plants.map((x) => x.id));
  return {
    id: step.id,
    chapterId: chapter.id,
    text: unstop(step.event_short || step.event),
    content: step.event,
    kinds: step.kinds,
    viewpoint: step.viewpoint,
    effect: step.result || step.situation,
    lineId: step.line_id || "",
    plants: step.plants,
    closes: step.closes,
    people: uniqueRefs([...step.uses, ...step.new].filter(isPerson).concat(named)),
    // 它埋下的伏笔，后面哪几章又提到、又收了
    again: seen.filter((x) => x.chapterId !== chapter.id && own.has(x.seedId)).map((x) => x.chapterId),
  };
}

function stateOf(chapter, writing) {
  if (chapter.id === writing) return "writing";
  return { done: "done", partial: "broken" }[chapter.status] || "empty";
}

function toStage(g, names) {
  const turns = g.turns.map((x) => ({ text: x.text, chapterId: x.chapter_id || "", written: !!x.chapter_id }));
  const refs = g.refs.map((ref) => names[ref]).filter(Boolean);
  const { id, n: no, name, goal, situation, pace, ending = "", before, after, ended } = g;
  return { id, no, name, goal, situation, pace, ending, before, after, ended, turns, refs, canTurn: !ended && pace !== SLOW };
}

/**
 * route 是后端那一份；writing 是正在写的那一章的 id；finished 是作者说过这张故事卡写完了；draft 是右边正摆着的草稿 { kind, name }；
 * firstNo 是这张卡的头一章在全书是第几章：章自己带着号，一章都还没有时才用得上。
 * → { stages, chapters, next, ended, last }
 *   chapters  { id, no, stageId, state: done｜writing｜broken｜empty, title, point 这一章那件事的一句话, content, rise 往目标走了一步, kinds 主要那件挂的种类, bare 这一章只有插曲, level 走到第几格,
 *               turning, choice, options, effect, lineId, plants, closes, people, asides }
 *   next      前面都写完了，还没定的下一章 { no, chapterId 后端已经占了位的那一章, turning 它就是转折点, label }；不该有就是 null
 *   ended     眼下这个阶段写完了；last 是最后一张阶段卡
 */
export function storyOf(route, { writing = "", finished = false, draft = null, firstNo = 1 } = {}) {
  const stages = route.stages.map((g) => toStage(g, route.names || {}));
  const steps = new Map(route.steps.map((s) => [s.id, s]));
  const seen = route.chapters.flatMap((c) => c.step_ids.flatMap((id) => [...steps.get(id).recalls, ...steps.get(id).closes].map((x) => ({ seedId: x.id, chapterId: c.id }))));
  let level = 0;
  let no = firstNo - 1;
  const chapters = route.chapters.map((c) => {
    const own = c.step_ids.map((id) => steps.get(id));
    const main = own.filter((s) => !s.aside);
    const first = main[0];
    const state = stateOf(c, writing);
    const rise = main.some((s) => s.advance);
    if (rise && state === "done") level += 1;
    no = c.no || no + 1; // 还没轮到给号的，接着前一章数
    return {
      id: c.id,
      no,
      stageId: c.stage_id,
      state,
      title: c.title || unstop(first?.event_short || first?.event || ""),
      named: !!c.title, // 假的话 title 是这一章的打算，不是章名
      point: unstop(first?.event_short || first?.event || ""),
      content: main.map((s) => s.event).join("\n"),
      rise,
      kinds: [...new Set(main.flatMap((s) => s.kinds))],
      viewpoint: main.find((s) => s.viewpoint)?.viewpoint || "",
      bare: own.length > 0 && own.every(isAside),
      level,
      turning: main.some((s) => s.turning),
      choice: first?.choice || "",
      options: first?.options || [],
      effect: main.map((s) => s.result || s.situation).filter(Boolean).join("\n"),
      lineId: main.find((s) => s.line_id)?.line_id || "",
      plants: main.flatMap((s) => s.plants),
      closes: main.flatMap((s) => s.closes),
      people: c.people,
      asides: state === "done" ? own.filter(isAside).map((s) => toAside(s, c, seen)) : [],
      settled: own.length > 0,
      stepIds: c.step_ids,
    };
  });
  const last = stages[stages.length - 1] || null;
  // 没有点的待写章不算定好了：它就是「下一章」，不另画一个
  const spare = chapters.length && chapters[chapters.length - 1].state === "empty" && !chapters[chapters.length - 1].settled ? chapters.pop() : null;
  // 前面还有没写完的（断了的、定好了没写的）：接下来是写它，不是定下一章
  const unwritten = chapters.some((c) => c.state === "broken" || c.state === "empty");
  const open = last && !last.ended && !finished && !writing && !unwritten;
  const next = open ? { no: spare?.no || no + 1, chapterId: spare?.id || "", turning: draft?.kind === "turn", label: draft?.kind === "chapter" ? draft.name || "" : "" } : null;
  return { stages, chapters, next, last, ended: !!last?.ended, finished };
}

const touches = (chapter, lineId) => chapter.state === "done" && (chapter.lineId === lineId || chapter.asides.some((q) => q.lineId === lineId));
export const chaptersOnLine = (story, lineId) => story.chapters.filter((c) => touches(c, lineId));

// 图上面摆哪几条线：这张卡里写到过的，最多三条；线多了挑写得最多的
const LEGEND_MAX = 3;
const KEEP_ORDER_UP_TO = 4;
export function legendOf(story, lines) {
  const counted = lines.map((line) => ({ line, n: chaptersOnLine(story, line.id).length })).filter((x) => x.n);
  if (lines.length > KEEP_ORDER_UP_TO) counted.sort((a, b) => b.n - a.n);
  return counted.slice(0, LEGEND_MAX).map((x) => x.line);
}

// 停在一条线上时小卡片里写什么。places 是 [{ no, text }]，太多就中间省掉，skipped 是省了几处
const PLACES_MAX = 6;
export function lineStory(story, line) {
  const all = chaptersOnLine(story, line.id).map((c) => {
    const asides = c.asides.filter((q) => q.lineId === line.id);
    return { no: c.no, text: asides.length ? asides.map((q) => q.text).join("；") : c.title };
  });
  const many = all.length > PLACES_MAX;
  return {
    line,
    count: all.length,
    from: all[0]?.no,
    to: all[all.length - 1]?.no,
    head: many ? all.slice(0, 2) : all,
    skipped: many ? all.length - 5 : 0,
    tail: many ? all.slice(-3) : [],
    open: (line.seeds || []).filter((s) => !s.closeStepId && !s.closeText).map((s) => s.plantText),
  };
}
