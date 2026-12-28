// 作者在 AI 起草的四种卡（阶段卡、这一章写什么、转折点、开写前给他看的那段话）上动过什么，和他点了按钮要交出去的回答。不碰页面。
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
  // own 是他自己写的；mode 是正看着哪一边（OWN 自己写｜"ideas" 三条主意），他没换过是空的，见 modeOf
  chapter: () => ({ mode: "", on: {}, texts: {}, own: "", turn: false, goal: null, opinion: "" }),
  turn: () => ({ what: null, pick: 0, texts: {}, effects: {}, own: "", opinion: "" }),
  // 按句子的 id、名字原来的写法记：gone 去掉了哪几句，renamed 改成了什么，refused 不要哪几个名字
  brief: () => ({ texts: {}, gone: {}, weight: null, renamed: {}, refused: {}, ends: null, opinion: "" }),
};
// 草稿自己带着他先前挑的（从转折点退回来的、换过一批留着的、撤销以后摆回来的）：照着勾上、填上
const CHOSEN = {
  stage: () => ({}),
  chapter: chosen,
  turn: ({ pick, own }) => ({ pick: own ? OWN : pick || 0, own: own || "" }),
  brief: () => ({}),
};
function chosen({ picked: mine = [], own = "", write_turn: turn = false, goal = "" }) {
  const texts = Object.fromEntries(mine.filter((x) => x.text != null).map((x) => [x.n, x.text]));
  return { on: Object.fromEntries(mine.map((x) => [x.n, true])), texts, own, turn: !!turn, goal: goal || null };
}
// of 是对着哪一份草稿改的；asked 是他刚请 AI 重来的那一次，新的一份到了照它接上
export const newEdits = ({ draft }) => ({ of: draft.id, asked: null, ...BLANK[draft.kind](), ...CHOSEN[draft.kind](draft.body) });

const leftOver = (opinion, asked) => (opinion.trim() === asked?.text ? "" : opinion); // 交出去的那句不留
const CARRY = {
  // 他写过的格子 AI 不盖。只换转折点时，换掉的是头一个，他在别的几个上改的还在
  stage: ({ cells, names, opinion }, { body }, asked) => {
    const { turns, ...rest } = cells;
    const mine = turns && (asked?.key === "turn" ? [body.turns[0], ...turns.slice(1)] : turns);
    return { cells: { ...rest, ...(mine && { turns: mine }) }, names, opinion: leftOver(opinion, asked) };
  },
  // 留着的几条在新的一份里是第几条、怎么勾的，照新的一份说的
  chapter({ own, turn, goal, opinion }, { body }, asked) {
    const given = chosen(body);
    return { ...BLANK.chapter(), ...given, own: own.trim() ? own : given.own, turn: turn && !!body.turn, goal: goal ?? given.goal, opinion: leftOver(opinion, asked) };
  },
  turn: ({ own, pick, opinion }, _, asked) => ({ ...BLANK.turn(), own, pick: pick === OWN ? OWN : 0, opinion: leftOver(opinion, asked) }),
  // 他改过的字、去掉的句子随意见一起交了，新的一份就是照它们写的
  brief: ({ opinion }, _, asked) => ({ ...BLANK.brief(), opinion: leftOver(opinion, asked) }),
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

// ---- 这一章写什么：他自己写的框、AI 的三条主意，是同一份草稿的两边。第几条从 1 数 ----

export const modeOf = ({ body }, { mode }) => (body.ideas.length ? mode || "ideas" : OWN);
export const ideaText = ({ body }, { texts }, n) => texts[n] ?? body.ideas[n - 1].text;
export const pickedIn = ({ body }, { on }) => body.ideas.map((_, i) => i + 1).filter((n) => on[n]);
const textIfChanged = (draft, edits, n) => (changed(edits.texts[n], draft.body.ideas[n - 1].text) && edits.texts[n].trim() ? { text: edits.texts[n].trim() } : {});
const pickRows = (draft, edits) => pickedIn(draft, edits).map((n) => ({ n, ...textIfChanged(draft, edits, n) }));
export const hasPick = (draft, edits) => pickedIn(draft, edits).length > 0 || !!edits.own.trim() || edits.turn;
export function chapterAnswer(draft, edits) {
  const own = edits.own.trim();
  const body = { picked: pickRows(draft, edits) };
  if (own) body.own = own;
  if (edits.turn) body.turn = true;
  if (changed(edits.goal, draft.stage.goal)) body.goal = edits.goal.trim();
  return { key: "yes", body };
}
// 换一批：勾着的留下，自己写的也还在；写了意见就照意见提
export const chapterRedo = (draft, edits) => ({ key: "redo", text: edits.opinion.trim(), keep: pickRows(draft, edits), body: chapterAnswer(draft, edits).body });

// ---- 转折点 ----

export const hasChoice = ({ pick, own }) => (pick === OWN ? !!own.trim() : pick > 0);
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
  return out;
}
export const turnAnswer = (draft, edits) => ({ key: "yes", body: turnCells(draft, edits) });
export const turnRedo = (draft, edits) => ({ key: "redo", text: edits.opinion.trim(), body: turnCells(draft, edits) });

// ---- 开写前给他看的那段话 ----

const quoted = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// 一次全换掉：换上去的字里碰巧有另一个名字，也不会再换一遍
function swap(text, pairs) {
  const to = new Map(pairs.filter(([a, b]) => a && a !== b));
  if (!to.size) return text;
  const any = [...to.keys()].sort((a, b) => b.length - a.length).map(quoted).join("|");
  return text.replace(new RegExp(any, "g"), (x) => to.get(x));
}
const newName = ({ name }, { renamed }) => renamed[name]?.trim() || name;
// 不要名字的，退回他原来的说法；他没说过，就写那是什么人
const calledIn = (x, edits) => (edits.refused[x.name] ? x.said || x.what : newName(x, edits));
const shown = ({ body }, edits, text) => swap(text, body.names.map((x) => [x.name, calledIn(x, edits)]));
// 他在换过名字的字上改：记的时候把名字换回原来的写法，以后再改名才跟着变。一个字的名字容易认错，不换
function unnamed({ body }, edits, text, was) {
  const mine = body.names.filter((x) => !edits.refused[x.name] && was.includes(x.name) && newName(x, edits).length > 1);
  return swap(text, mine.map((x) => [newName(x, edits), x.name]));
}
const textOf = ({ texts }, line) => texts[line.id] ?? line.text;
const remaining = ({ body }, edits) => body.lines.filter((x) => !edits.gone[x.id]);

// 摆出来的每一句 { id, text, ai 是 AI 补的、他还没改过, names 里面有哪几个新名字 }
export function briefLines(draft, edits) {
  const named = draft.body.names.filter((x) => !edits.refused[x.name]);
  return remaining(draft, edits).map((x) => ({
    id: x.id,
    text: shown(draft, edits, textOf(edits, x)),
    ai: x.by === "ai" && !changed(textOf(edits, x), x.text),
    names: named.filter((n) => textOf(edits, x).includes(n.name)).map((n) => newName(n, edits)),
  }));
}
export function writeLine(draft, edits, id, text) {
  const line = draft.body.lines.find((x) => x.id === id);
  edits.texts[id] = unnamed(draft, edits, text, line.text);
}
// 单独一行的那一句：着重写哪里、哪些一句带过
export function briefWeight(draft, edits) {
  const { weight, weight_by: by } = draft.body;
  const now = edits.weight ?? weight;
  return { text: shown(draft, edits, now), ai: by === "ai" && !changed(now, weight) };
}
export const writeWeight = (draft, edits, text) => (edits.weight = unnamed(draft, edits, text, draft.body.weight));
// 那段话里还写着的几个新名字：{ name 原来的写法, called 现在叫什么, instead 不要名字时写成什么, refused }
export function briefNames(draft, edits) {
  const text = remaining(draft, edits).map((x) => textOf(edits, x)).join("") + (edits.weight ?? draft.body.weight);
  return draft.body.names
    .filter((x) => text.includes(x.name))
    .map((x) => ({ name: x.name, what: x.what, said: x.said, called: edits.renamed[x.name] ?? x.name, instead: x.said || x.what, refused: !!edits.refused[x.name] }));
}
export const briefEnds = ({ body }, { ends }) => ends ?? !!body.ends_stage;
export const briefReady = (draft, edits) => remaining(draft, edits).some((x) => textOf(edits, x).trim());

function briefCells(draft, edits) {
  const { body } = draft;
  const out = {};
  const kept = remaining(draft, edits).filter((x) => textOf(edits, x).trim());
  const lines = kept.map((x) => (changed(edits.texts[x.id], x.text) ? { id: x.id, text: textOf(edits, x).trim() } : { id: x.id }));
  if (lines.length < body.lines.length || lines.some((x) => x.text)) out.lines = lines;
  if (changed(edits.weight, body.weight)) out.weight = edits.weight.trim();
  const names = body.names.filter((x) => edits.refused[x.name] || newName(x, edits) !== x.name);
  if (names.length) out.names = names.map((x) => ({ name: x.name, to: edits.refused[x.name] ? "" : newName(x, edits) }));
  if (briefEnds(draft, edits) !== !!body.ends_stage) out.ends_stage = briefEnds(draft, edits);
  return out;
}
export const briefAnswer = (draft, edits, onlyFirst = false) => ({ key: "yes", body: { ...briefCells(draft, edits), ...(onlyFirst && { only_first: true }) } });
export const briefRedo = (draft, edits) => ({ key: "redo", text: edits.opinion.trim(), body: briefCells(draft, edits) });

// 照意见重来以后动过的几处，按是哪句意见分开：[{ wish, rows: [{ before, now }] }]
export function briefChanges({ body }) {
  const groups = new Map();
  for (const x of body.changed || []) {
    const now = x.what === "drop" ? "" : body.lines.find((line) => line.id === x.id)?.text || "";
    groups.set(x.wish, [...(groups.get(x.wish) || []), { before: x.before, now }]);
  }
  return [...groups].map(([wish, rows]) => ({ wish, rows }));
}

// 退回上一步时，他在那段话里亲手写的字：[{ was 原来那句, now }]。was 是空的是另外写的
export function briefWords(draft, edits) {
  const { lines, names, weight } = draft.body;
  const written = lines.filter((x) => !edits.gone[x.id] && changed(edits.texts[x.id], x.text) && edits.texts[x.id].trim()).map((x) => ({ was: x.text, now: shown(draft, edits, edits.texts[x.id].trim()) }));
  const called = names.filter((x) => !edits.refused[x.name] && newName(x, edits) !== x.name).map((x) => ({ was: "", now: `${x.said || x.what}叫${newName(x, edits)}。` }));
  const stress = changed(edits.weight, weight) && edits.weight.trim() ? [{ was: "", now: shown(draft, edits, edits.weight.trim()) }] : [];
  return [...written, ...called, ...stress];
}
/**
 * 上一步那张卡 card 重新摆出来了，把这几处字接上去：原来那句在他写的、勾的里面就换掉，不在就接在他自己写的后面。
 * 转折点那张卡上没有地方写这一章的事，返回 null。
 */
export function bringBack(card, words) {
  if (card.draft.kind !== "chapter") return null;
  const edits = newEdits(card);
  for (const { was, now } of words) {
    const n = pickedIn(card.draft, edits).find((i) => was && ideaText(card.draft, edits, i).includes(was));
    if (n) edits.texts[n] = ideaText(card.draft, edits, n).replace(was, () => now);
    else if (was && edits.own.includes(was)) edits.own = edits.own.replace(was, () => now);
    else edits.own += now;
  }
  return edits;
}
// 退到转折点那张卡：下次再看到这段话时，他改过的几句先填在修改意见里
export const remindOf = (words) => ({ of: "", asked: null, ...BLANK.brief(), opinion: words.map((x) => x.now).join("") });

// ---- 照现在的重写 ----

const AGAIN = { stage: (draft, edits) => stageAgain(draft, edits, "redo"), chapter: chapterRedo, turn: turnRedo, brief: briefRedo };
// 材料改过了，照现在的重来一份：不带修改意见，他打到一半的那句留着；他改过、挑过的照样带上
export const againNow = (draft, edits) => AGAIN[draft.kind](draft, { ...edits, opinion: "" });
