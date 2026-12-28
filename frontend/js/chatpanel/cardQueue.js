// 「等你动手」的几张卡：谁排前面、还剩几件、打到一半的内容初始是什么。不碰页面。
import { newEdits } from "./ideaEdits.js";

const ORDER = { error: 0, question: 1, template: 1, confirm: 2, story: 2, blend: 2, stage_card: 2, chapter_ideas: 2, turning_point: 2, chapter_brief: 2, newcomers: 2, work: 2, proposal: 3, batch: 3 };

const LAST = 9; // 旁边那件活（审核）断了：不能把他正填着的卡顶下去

// 出错 → 等着才能往下走的问题 → 确认 → 建议；同一档按来的先后。first：作者在别处点名要处理的那张，排最前
export function queueCards(cards, first = "") {
  const rank = (c) => (c.id === first ? -1 : c.aside ? LAST : ORDER[c.type]);
  return cards.map((card, i) => ({ card, i })).sort((a, b) => rank(a.card) - rank(b.card) || a.i - b.i).map((x) => x.card);
}

export const batchItems = (card) => card.groups.flatMap((g) => g.items);
// 批量卡里这一样勾没勾上。一次采纳一批的先全勾上；他说了要逐条确认的（one_by_one），由他自己勾
export const isTicked = (card, draft, it) => !(draft.off[it.id] ?? !!(it.one_by_one ?? card.one_by_one));

// 作者在这张卡上填到一半的东西。收起、换到下一张再回来都还在
export function newDraft(card) {
  if (card.draft) return newEdits(card);
  if (card.type === "newcomers") return { things: {} }; // 每样他选了什么、改了哪几格
  if (card.type === "story") return { premise: "", name: "", scenes: [], scene: "", given: [] }; // given：AI 想过的几个梗概
  return {
    own: "",
    reason: "",
    off: {}, // 批量卡里他点过的：true 去掉了，false 勾上了，见 isTicked
    notes: {}, // 批量卡里对哪一样写了什么意见
    value: card.input?.value || "",
  };
}
