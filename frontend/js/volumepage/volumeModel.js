import { circled } from "../labels/base.js";
import { cut, layoutRoute, lineRuns, stageSilhouette } from "../route/layout.js";

// 卷纲页要显示的东西，都从后端给的一卷里算出来。纯函数，不碰页面元素。
// volume = { id, name, state, premise: { text, by }, ending: { text, by }, opening, can_demote, lines, cards }
// card = { id, name, premise, chapters: { first, last, done, total } | null, stages: [{ id, name, intro }], steps }
// 步的形状和 RouteMap 的一样；stageId 是它在哪张阶段卡，written 是写成章了没有。
const TURN = 12; // 转折的短句最多几个字；后端没给短句时截断
const short = (words, full) => words || cut(full || "", TURN);

// 每张卡现在到哪了
export function describeCards(volume) {
  return volume.cards.map((card, i) => {
    const pushed = card.steps.length > 0;
    const chapters = card.chapters;
    const done = !!chapters && chapters.total > 0 && chapters.done >= chapters.total;
    const written = card.steps.findIndex((s) => !s.written);
    return {
      ...card,
      no: circled(i + 1),
      index: i,
      pushed,
      done: pushed && done,
      writtenSteps: written < 0 ? card.steps.length : written,
      lastWritten: chapters?.done ? chapters.first + chapters.done - 1 : 0,
      left: chapters ? chapters.total - chapters.done : 0,
    };
  });
}
export const currentCard = (cards) => cards.find((c) => c.pushed && !c.done) || null;

export function countCards(cards) {
  const done = cards.filter((c) => c.done).length;
  return {
    cards: cards.length,
    done,
    blank: cards.filter((c) => !c.pushed).length,
    pushed: cards.filter((c) => c.pushed).length,
    lastChapter: Math.max(0, ...cards.map((c) => c.lastWritten)),
    state: !cards.length ? "new" : done === cards.length ? "done" : "writing",
  };
}

// 底条「下一步」：有推演过没写完的先写它；都写完了去推没推演的；全写完了问继续还是开下一卷
export function nextStep(cards) {
  if (!cards.length) return { kind: "empty", card: null };
  const writing = currentCard(cards);
  if (writing) return { kind: "write", card: writing };
  const blank = cards.find((c) => !c.pushed);
  return blank ? { kind: "push", card: blank } : { kind: "done", card: null };
}

// 整卷连成一条路：步按卡的先后接起来，一张卡一个分区，步号写卡内第几步
export function joinRoute(cards) {
  const steps = cards.flatMap((card) => card.steps.map((s, i) => ({ ...s, no: i + 1, stageId: card.id, cardStageId: s.stageId })));
  const zones = cards.map((c) => ({ id: c.id, no: c.no, name: c.name || c.label || "", premise: c.premise }));
  const first = steps.find((s) => !s.written);
  const lastDone = countCards(cards).lastChapter;
  return { steps, zones, now: first && steps.indexOf(first) > 0 ? { beforeStepId: first.id, chapter: lastDone } : null };
}

export const layoutVolume = (route) =>
  layoutRoute(route.steps.map((s) => ({ ...s, altCount: s.pending ? 0 : (s.options || []).length })), { zones: route.zones.map((z) => z.id) });

/**
 * 一排格子：故事卡那一排、点开以后的阶段卡那一排，用同一个做法。
 * groups：[{ id, no, name, note, steps, writtenSteps, ... }]，steps 是这一格自己的步。
 * 返回 [{ group, segments, shape, dividers, turn }]：segments 细路（一步一截）；shape 小图的起伏；turn 和前一格之间的转折（第一格没有）。
 */
export function stripCells(groups) {
  const steps = groups.flatMap((g) => g.steps.map((s) => ({ ...s, stageId: g.id })));
  const layout = layoutRoute(steps, {});
  const segments = lineRuns(steps);
  let at = 0;
  return groups.map((group, i) => {
    const own = segments.slice(at, at + group.steps.length);
    at += group.steps.length;
    const written = group.writtenSteps ?? group.steps.length;
    const full = stageSilhouette(layout, group.id);
    const lines = new Map(group.steps.map((s) => [s.id, s]));
    return {
      group,
      segments: own,
      shape: full.points,
      written: written > 0 ? stageSilhouette(layout, group.id, written).points : [],
      dots: full.dots.map((d) => ({ ...d, lineId: lines.get(d.id).lineId, written: !!lines.get(d.id).written })),
      dividers: stageCuts(group.steps),
      turn: i ? turnAfter(groups[i - 1], groups[i - 1].steps.length ? segments[at - own.length - 1] : null) : null,
    };
  });
}

// 一张卡里阶段卡的分界在第几步后面（百分比）
function stageCuts(steps) {
  const cuts = [];
  steps.forEach((s, i) => i && s.cardStageId !== steps[i - 1].cardStageId && cuts.push((i / steps.length) * 100));
  return cuts;
}

// 前一格最后那个变故和他怎么选。前一格没推演、或者一个变故都没有，就没有转折
function turnAfter(group, segment) {
  const step = [...group.steps].reverse().find((s) => s.event);
  if (!step) return { step: null, segment, event: "", choice: "" };
  return { step, segment, event: short(step.eventShort, step.event), choice: short(step.choiceShort, step.choice) };
}
