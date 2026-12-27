// 待处理：后端算出来的那一份（形状见接线对照 0.3），这里只管归到哪一页、数几件。全是纯函数。
import { COMMON } from "../labels/base.js";
import { refId, refType } from "../ui/refs.js";
import { IDEAS } from "./labels.js";

// 建议不催他，不算件数
export const isTip = (item) => item.kind === "tip";
// 不答也能往下做的（canWait）：建议，和推完了留着看的问题。推演停在上面等他答的问题不算
const canWait = (item) => isTip(item) || (item.kind === "issue" && !item.id.startsWith("ask:"));

const QUOTED = "原文：";
// 问题、建议的说明是几行连着给的：哪里不对、原文、怎么改。拆成一行一样，改法前面写明是改法
function pointsOf({ kind, body }) {
  if (!["issue", "tip"].includes(kind) || !body) return null;
  const [wrong, ...rest] = body.split("\n");
  return [{ label: "", text: wrong }, ...rest.map((x) => (x.startsWith(QUOTED) ? { label: COMMON.original, text: x.slice(QUOTED.length) } : { label: COMMON.fix, text: x, tone: "changes" }))];
}

/**
 * 后端给的一件 → 页面上的样子。nameOf(卡 id) 是现在怎么叫那张卡，stepNo(步 id) 是第几步，不知道就空着；
 * lastStage 是这张卡最后一个阶段 { name, before }，新起草的阶段卡上要写它怎么收的尾。
 * 多 from（出自哪张卡第几步，标题里写了的不重复）、points（[{ label, text }]，有它就不用 body）、canWait；AI 起草的三种卡（draft）换成页面的叫法，ai 是淡黄的那种卡。
 */
export function toItem(item, { nameOf, stepNo, lastStage = null }) {
  if (item.draft) return { ...item, ...IDEAS[item.type](item.draft, item.title), link: "", last: lastStage, canWait: false };
  const card = item.card_id ? nameOf(item.card_id) : "";
  const step = refType(item.link || "") === "step" ? stepNo(refId(item.link)) : 0;
  const from = step ? [card, item.title.includes(COMMON.step(step)) ? "" : COMMON.step(step)].filter(Boolean).join(" · ") : "";
  return { ...item, from, points: pointsOf(item), canWait: canWait(item) };
}

// 批量的一条里有几样算几件，和故事卡页「待处理」的数法一样
const sizeOf = (item) => (item.type === "batch" ? item.groups.reduce((n, g) => n + g.items.length, 0) : 1);
export const countInbox = (items) => items.reduce((n, x) => n + (isTip(x) ? 0 : sizeOf(x)), 0);

const volumeOf = (item) => (refType(item.link || "") === "volume" ? refId(item.link) : "");

// 是这张卡、这一卷自己的；侧栏上的数照它
export const ownInbox = (items, { type, id }) => items.filter((x) => (type === "card" ? x.card_id === id : volumeOf(x) === id));

/**
 * 摆在哪一页：故事卡的在那张卡，卷纲的在那一卷，别的在世界观页。写完一章带出来的新人物、新线不属于哪张卡，
 * 只摆在世界观页他就看不到了，所以等点头的新内容在哪一页都摆着。
 * place 是 { kind: world｜lines｜volume｜card, id }，cardIds 是这一卷里的卡。
 */
export function inboxAt(items, { kind, id }, cardIds = []) {
  const loose = (x) => !x.card_id && !volumeOf(x);
  if (kind === "world") return items.filter(loose);
  const mine = (x) => (kind === "card" ? x.card_id === id : volumeOf(x) === id || cardIds.includes(x.card_id));
  return items.filter((x) => (kind !== "lines" && mine(x)) || (loose(x) && x.kind === "new"));
}

// 从别处点「待处理」：去这一件所在的那一页
export const homeOf = (item) => (item.card_id ? `card:${item.card_id}` : volumeOf(item) ? item.link : "page:world");
