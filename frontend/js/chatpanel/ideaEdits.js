// 作者在 AI 起草的三种卡（阶段卡、这一章写什么、转折点）上动过什么，和他点了按钮要交出去的回答。不碰页面。
// 只记他动过的，没动的照卡上的：换一份草稿时，他改过的字才接得到新的一份上。卡是 card.draft，形状见接线对照「待处理里草稿那一件」。
import { SLOW } from "../labels/base.js";

export const OWN = "own"; // 转折点：选的是自己写的那一种

// 同一件事的几份草稿（重来、换一个都会换编号）用同一个位置记他打的字；别的卡用自己的编号
export function slotOf({ id, card_id: cardId, draft }) {
  if (!draft) return id;
  return `idea:${cardId}:${draft.kind}:${isAddedTurn(draft) ? draft.stage.id : draft.no}`;
}
// 给已经定下的阶段加一个转折点，不是新的阶段卡
export const isAddedTurn = ({ kind, stage }) => kind === "stage" && !!stage;

const BLANK = {
  stage: () => ({ cells: {}, names: {}, opinion: "" }),
  chapter: () => ({ on: {}, texts: {}, ends: {}, own: "", ownEnds: false, turn: false, goal: null }),
  turn: () => ({ what: null, pick: 0, texts: {}, effects: {}, own: "", ends: false, opinion: "" }),
};
// of 是对着哪一份草稿改的；asked 是他刚请 AI 重来的那一次，新的一份到了照它接上
export const newEdits = ({ draft }) => ({ of: draft.id, asked: null, ...BLANK[draft.kind]() });

const only = (object, keys) => Object.fromEntries(Object.entries(object).filter(([key]) => keys.includes(Number(key))));

const CARRY = {
  // 他写过的格子 AI 不盖。只换转折点时，换掉的是头一个，他在别的几个上改的还在
  stage: ({ cells, names, opinion }, { body }, asked) => {
    const { turns, ...rest } = cells;
    const mine = turns && (asked?.key === "turn" ? [body.turns[0], ...turns.slice(1)] : turns);
    return { cells: { ...rest, ...(mine && { turns: mine }) }, names, opinion: opinion.trim() === asked?.text ? "" : opinion };
  },
  // 留着的几条还勾着，字已经在新的一份里了
  chapter: ({ on, ends, own, ownEnds, turn, goal }, { body }, asked) => {
    const kept = (asked?.keep || []).map((x) => x.n);
    const used = !!own.trim() && own.trim() === asked?.text;
    return { ...BLANK.chapter(), on: only(on, kept), ends: only(ends, kept), own: used ? "" : own, ownEnds: !used && ownEnds, turn: turn && !!body.turn, goal };
  },
  turn: ({ own, pick, ends, opinion }, _, asked) => ({ ...BLANK.turn(), own, ends, pick: pick === OWN ? OWN : 0, opinion: opinion.trim() === asked?.text ? "" : opinion }),
};
export const carryOver = (edits, { draft }) => ({ of: draft.id, asked: null, ...CARRY[draft.kind](edits, draft, edits.asked) });

const changed = (now, was) => now != null && now.trim() !== (was || "");
const LAST = ["last_after", "last_ending", "last_outcome"];

// ---- 阶段卡 ----

export const cellOf = ({ body }, { cells }, key) => cells[key] ?? body[key] ?? "";
export const turnsOf = ({ body }, { cells }) => cells.turns ?? body.turns;
export const refsOf = ({ body }, { cells }) => cells.refs ?? body.refs;
function changedCells({ body }, { cells }) {
  const out = {};
  for (const [key, now] of Object.entries(cells)) {
    if (key === "turns") out.turns = now.filter((t) => t.text.trim()).map((t) => ({ ...t, text: t.text.trim() }));
    else if (key === "refs") out.refs = now;
    else if (changed(now, body[key])) out[key] = now.trim();
  }
  return out;
}
export const stageAnswer = (draft, edits) => ({ key: "yes", body: changedCells(draft, edits) });
// 结束这张故事卡：只带上一段的那几格
export const finishAnswer = (draft, edits) => ({ key: "yes", body: { finish: true, ...Object.fromEntries(Object.entries(changedCells(draft, edits)).filter(([key]) => LAST.includes(key))) } });
// 草稿上写的是舒缓时 AI 不提转折点，他在卡上换了节奏后台也还不知道：只能自己写
export const canAskTurn = ({ body }) => body.pace !== SLOW;

// ---- 这一章写什么。第几条从 1 数 ----

export const ideaText = ({ body }, { texts }, n) => texts[n] ?? body.ideas[n - 1].text;
export const ideaEnds = ({ body }, { ends }, n) => ends[n] ?? !!body.ideas[n - 1].ends_stage;
const picked = ({ body }, { on }) => body.ideas.map((_, i) => i + 1).filter((n) => on[n]);
const textIfChanged = (draft, edits, n) => (changed(edits.texts[n], draft.body.ideas[n - 1].text) && edits.texts[n].trim() ? { text: edits.texts[n].trim() } : {});
export const hasPick = (draft, edits) => picked(draft, edits).length > 0 || !!edits.own.trim() || edits.turn;
export function chapterAnswer(draft, edits) {
  const own = edits.own.trim();
  const flag = (n) => (ideaEnds(draft, edits, n) !== !!draft.body.ideas[n - 1].ends_stage ? { ends_stage: ideaEnds(draft, edits, n) } : {});
  const body = { picked: picked(draft, edits).map((n) => ({ n, ...textIfChanged(draft, edits, n), ...flag(n) })) };
  if (own) body.own = own;
  if (own && edits.ownEnds) body.own_ends_stage = true;
  if (edits.turn) body.turn = true;
  if (changed(edits.goal, draft.stage.goal)) body.goal = edits.goal.trim();
  return { key: "yes", body };
}
// 换一批：勾着的留下；下面那格写了字就是意见
export const chapterRedo = (draft, edits) => ({ key: "redo", text: edits.own.trim(), keep: picked(draft, edits).map((n) => ({ n, ...textIfChanged(draft, edits, n) })) });

// ---- 转折点 ----

export const hasChoice = ({ pick, own }) => (pick === OWN ? !!own.trim() : pick > 0);
export function turnAnswer({ body }, edits) {
  const { what, pick, texts, effects, own, ends } = edits;
  const out = {};
  if (changed(what, body.what)) out.what = what.trim();
  if (pick === OWN) out.own = own.trim();
  else {
    const way = body.options[pick - 1];
    out.pick = { n: pick };
    if (changed(texts[pick], way.text)) out.pick.text = texts[pick].trim();
    if (changed(effects[pick], way.effect)) out.pick.effect = effects[pick].trim();
  }
  if (ends) out.ends_stage = true;
  return { key: "yes", body: out };
}
