// 待处理：后端算出来的那一份（形状见接线对照 0.3），这里只管归到哪一页、数几件。全是纯函数。
import { refId, refType } from "../ui/refs.js";

// 建议不催他，不算件数
export const isTip = (item) => item.kind === "tip";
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

// 作者点了「开始推演」：先定起点、终点。回答和待处理是同一种
export const pushCard = (cardId, name, { aims }) => ({
  id: `push:${cardId}`, card_id: cardId, kind: "decision", type: "push", title: `推演「${name}」`, push: { origin: aims.opening, ending: aims.endpoint, needs_pace: !aims.pace },
});
