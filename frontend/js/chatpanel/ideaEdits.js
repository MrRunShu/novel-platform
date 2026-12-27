// 作者在 AI 起草的三种卡（阶段卡、这一章写什么、转折点）上动过什么，和他点了按钮要交出去的回答。不碰页面。
// 只记他动过的，没动的照卡上的：换一份草稿时，他改过的字才接得到新的一份上。卡是 card.draft，形状见接线对照「待处理里草稿那一件」。

export const OWN = "own"; // 转折点：选的是自己写的那一种

// 同一件事的几份草稿（重来、换一个都会换编号）用同一个位置记他打的字；别的卡用自己的编号。
// 一张故事卡上同时只有一份草稿，认卡和种类就够：第几章会变（删了前面一章），不能拿来认
export function slotOf({ id, card_id: cardId, draft }) {
  if (!draft) return id;
  return `idea:${cardId}:${draft.kind}${isAddedTurn(draft) ? `:${draft.stage.id}` : ""}`;
}
// 给已经定下的阶段加一个转折点，不是新的阶段卡
export const isAddedTurn = ({ kind, stage }) => kind === "stage" && !!stage;

const BLANK = {
  stage: () => ({ cells: {}, names: {}, opinion: "" }),
  // turnEnds：写转折点那一章写完、阶段完没完，他没说过是 null，跟着勾上的那几条
  chapter: () => ({ on: {}, texts: {}, ends: {}, own: "", ownEnds: false, turn: false, turnEnds: null, goal: null, opinion: "" }),
  turn: () => ({ what: null, pick: 0, texts: {}, effects: {}, own: "", ends: null, opinion: "" }),
};
// 草稿自己带着他先前挑的（从转折点退回来的、换过一批留着的、撤销以后摆回来的）：照着勾上、填上
const CHOSEN = {
  stage: () => ({}),
  chapter: chosen,
  turn: ({ pick, own }) => ({ pick: own ? OWN : pick || 0, own: own || "" }),
};
function chosen({ picked: mine = [], own = "", own_ends_stage: ownEnds = false, goal = "" }) {
  const cell = (key) => Object.fromEntries(mine.filter((x) => x[key] != null).map((x) => [x.n, x[key]]));
  return { on: Object.fromEntries(mine.map((x) => [x.n, true])), texts: cell("text"), ends: cell("ends_stage"), own, ownEnds, goal: goal || null };
}
// of 是对着哪一份草稿改的；asked 是他刚请 AI 重来的那一次，新的一份到了照它接上
export const newEdits = ({ draft }) => ({ of: draft.id, asked: null, ...BLANK[draft.kind](), ...CHOSEN[draft.kind](draft.body) });

const CARRY = {
  // 他写过的格子 AI 不盖。只换转折点时，换掉的是头一个，他在别的几个上改的还在
  stage: ({ cells, names, opinion }, { body }, asked) => {
    const { turns, ...rest } = cells;
    const mine = turns && (asked?.key === "turn" ? [body.turns[0], ...turns.slice(1)] : turns);
    return { cells: { ...rest, ...(mine && { turns: mine }) }, names, opinion: opinion.trim() === asked?.text ? "" : opinion };
  },
  // 留着的几条在新的一份里是第几条、怎么勾的，照新的一份说的
  chapter: ({ own, ownEnds, turn, turnEnds, goal, opinion }, { body }, asked) => ({ ...BLANK.chapter(), ...chosen(body), own, ownEnds, turn: turn && !!body.turn, turnEnds, goal, opinion: opinion.trim() === asked?.text ? "" : opinion }),
  turn: ({ own, pick, ends, opinion }, _, asked) => ({ ...BLANK.turn(), own, ends, pick: pick === OWN ? OWN : 0, opinion: opinion.trim() === asked?.text ? "" : opinion }),
};
export const carryOver = (edits, { draft }) => ({ of: draft.id, asked: null, ...CARRY[draft.kind](edits, draft, edits.asked) });

const changed = (now, was) => now != null && now.trim() !== (was || "");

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
// 结束这张故事卡：只带上一段那一格。上一段怎么收的尾、目标怎么样了不给他看，不带就照草稿上原来的
export function finishAnswer(draft, edits) {
  const { last_after: after } = changedCells(draft, edits);
  return { key: "yes", body: { finish: true, ...(after !== undefined && { last_after: after }) } };
}
// 重来、换一个转折点：他改过、还没交的也带上，AI 看得到，新的一份照他的
export const stageAgain = (draft, edits, key) => ({ key, text: key === "redo" ? edits.opinion.trim() : "", body: changedCells(draft, edits) });

// ---- 这一章写什么。第几条从 1 数 ----

export const ideaText = ({ body }, { texts }, n) => texts[n] ?? body.ideas[n - 1].text;
export const ideaEnds = ({ body }, { ends }, n) => ends[n] ?? !!body.ideas[n - 1].ends_stage;
const picked = ({ body }, { on }) => body.ideas.map((_, i) => i + 1).filter((n) => on[n]);
const textIfChanged = (draft, edits, n) => (changed(edits.texts[n], draft.body.ideas[n - 1].text) && edits.texts[n].trim() ? { text: edits.texts[n].trim() } : {});
export const hasPick = (draft, edits) => picked(draft, edits).length > 0 || !!edits.own.trim() || edits.turn;
// 写转折点的那一章写完，阶段完没完：他没说过，就看一起勾上的几条
export const turnEnds = (draft, edits) => edits.turnEnds ?? ((!!edits.own.trim() && edits.ownEnds) || picked(draft, edits).some((n) => ideaEnds(draft, edits, n)));
export function chapterAnswer(draft, edits) {
  const own = edits.own.trim();
  const flag = (n) => (ideaEnds(draft, edits, n) !== !!draft.body.ideas[n - 1].ends_stage ? { ends_stage: ideaEnds(draft, edits, n) } : {});
  const body = { picked: picked(draft, edits).map((n) => ({ n, ...textIfChanged(draft, edits, n), ...flag(n) })) };
  if (own) body.own = own;
  if (own && edits.ownEnds) body.own_ends_stage = true;
  if (edits.turn) body.turn = true;
  if (edits.turn && edits.turnEnds != null) body.turn_ends_stage = edits.turnEnds;
  if (changed(edits.goal, draft.stage.goal)) body.goal = edits.goal.trim();
  return { key: "yes", body };
}
// 换一批：勾着的留下，自己写的也还在；写了意见就照意见提
export const chapterRedo = (draft, edits) => ({
  key: "redo",
  text: edits.opinion.trim(),
  keep: picked(draft, edits).map((n) => ({ n, ...textIfChanged(draft, edits, n) })),
  body: chapterAnswer(draft, edits).body,
});

// ---- 转折点 ----

export const hasChoice = ({ pick, own }) => (pick === OWN ? !!own.trim() : pick > 0);
export const turnDone = ({ body }, { ends }) => ends ?? !!body.ends_stage;
function turnCells(draft, edits) {
  const { body } = draft;
  const { what, pick, texts, effects, own } = edits;
  const out = {};
  if (changed(what, body.what)) out.what = what.trim();
  if (pick === OWN) out.own = own.trim();
  else if (pick) {
    const way = body.options[pick - 1];
    out.pick = { n: pick };
    if (changed(texts[pick], way.text)) out.pick.text = texts[pick].trim();
    if (changed(effects[pick], way.effect)) out.pick.effect = effects[pick].trim();
  }
  if (turnDone(draft, edits) !== !!body.ends_stage) out.ends_stage = turnDone(draft, edits);
  return out;
}
export const turnAnswer = (draft, edits) => ({ key: "yes", body: turnCells(draft, edits) });
export const turnRedo = (draft, edits) => ({ key: "redo", text: edits.opinion.trim(), body: turnCells(draft, edits) });
