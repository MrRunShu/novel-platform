// 待处理：后端算出来的那一份（形状见接线对照 0.3），这里只管归到哪一页、数几件。全是纯函数。
import { COMMON } from "../labels/base.js";
import { failureOf } from "../review/model.js";
import { refId, refType } from "../ui/refs.js";
import { CLASH_NAME, FIXED, IDEAS } from "./labels.js";

// 建议不催他，不算件数
export const isTip = (item) => item.kind === "tip";
// 审核断了、改一条意见没改成，审核里点「解决」改好了的几段：都不挡着他往下写。sideJob 是审核那个位上最近的一件活
const isAside = (item, sideJob) => (item.id.startsWith("rework:") && !!item.review) || (item.type === "error" && (!!item.review || (!!sideJob && item.id === `job:${sideJob.id}`)));
// 不答也能往下做的（canWait）：他说过先放着的新内容；他说了要逐条确认的一批（在世界观页上一条条定）；建议，和推完了留着看的问题。推演停在上面等他答的问题不算
const canWait = (item) => isTip(item) || !!item.parked || !!item.one_by_one || (item.kind === "issue" && !item.id.startsWith("ask:"));

const WORKING = ["running", "waiting"];
const QUOTED = "原文：";
const CLASH = "会对不上的：";
// 问题、建议的说明是几行连着给的：哪里不对、原文、怎么改。拆成一行一样，改法前面写明是改法
function pointsOf({ kind, body, titled }) {
  if (!["issue", "tip"].includes(kind) || !body) return null;
  const lines = body.split("\n");
  const point = (x) => {
    if (x.startsWith(QUOTED)) return { label: COMMON.original, text: x.slice(QUOTED.length) };
    if (x.startsWith(CLASH)) return { label: CLASH_NAME, text: x.slice(CLASH.length) };
    return { label: COMMON.fix, text: x, tone: "changes" };
  };
  return titled ? lines.map(point) : [{ label: "", text: lines[0] }, ...lines.slice(1).map(point)]; // titled：哪里不对已经写在标题里
}

/**
 * 后端给的一件 → 页面上的样子。nameOf(卡 id) 是现在怎么叫那张卡，stepNo(步 id) 是第几步，不知道就空着；
 * lastStage 是这张卡最后一个阶段 { name, before }，新起草的阶段卡上要写它怎么收的尾。
 * sideJob 是审核那个位上最近的一件活，cardJob 是占着这张卡的。doing 是这张卡上正在干什么，要动这张卡的回答等它。aside 是不挡着往下写的几件：照样摆出来，排最后；failure 是这一条意见上一次没改成的原因。
 * 多 from（出自哪张卡第几步，标题里写了的不重复）、points（[{ label, text }]，有它就不用 body）、canWait；AI 起草的四种卡（draft）换成页面的叫法，ai 是淡黄的那种卡。
 */
export function toItem(item, { nameOf, stepNo, lastStage = null, sideJob = null, cardJob = null }) {
  if (item.draft) return { ...item, ...IDEAS[item.type](item.draft, item.title), link: "", last: lastStage, canWait: false };
  const card = item.card_id ? nameOf(item.card_id) : "";
  const step = refType(item.link || "") === "step" ? stepNo(refId(item.link)) : 0;
  const from = step ? [card, item.title.includes(COMMON.step(step)) ? "" : COMMON.step(step)].filter(Boolean).join(" · ") : "";
  // 照意见改好的正文：在左边看改前改后，没改成的几处写在卡里
  const fixed = item.edits && { tab: FIXED.tab, label: FIXED.label, title: FIXED.title(item.edits.length), no: FIXED.no, body: "", link: "", work: false };
  const aside = isAside(item, sideJob);
  return { ...item, ...fixed, ...(item.type === "newcomers" && { ai: true }), from: fixed ? "" : from, points: pointsOf(item), aside, failure: failureOf(item.id, sideJob), canWait: aside || canWait(item), doing: WORKING.includes(cardJob?.state) ? cardJob.label : "" };
}

// 他说了要逐条确认、还没定的那几样：几样，头一样去哪看。没有是 null
export function oneByOne(items) {
  const rest = items.filter((x) => x.one_by_one).flatMap((x) => x.groups.flatMap((g) => g.items));
  return rest.length ? { count: rest.length, link: rest.find((x) => x.link)?.link || "page:world" } : null;
}

// 等他定几件：一批新内容一次勾完，算一件
export const countInbox = (items) => items.filter((x) => !isTip(x)).length;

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
