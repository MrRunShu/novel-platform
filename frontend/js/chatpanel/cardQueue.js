// 「等你动手」的几张卡：谁排前面、还剩几件、打到一半的内容初始是什么。不碰页面。

const ORDER = { error: 0, question: 1, template: 1, confirm: 2, push: 2, blend: 2, proposal: 3, batch: 3 };

// 出错 → 等着才能往下走的问题 → 确认 → 建议；同一档按来的先后。first：作者在别处点名要处理的那张，排最前
export function queueCards(cards, first = "") {
  const rank = (c) => (c.id === first ? -1 : ORDER[c.type]);
  return cards.map((card, i) => ({ card, i })).sort((a, b) => rank(a.card) - rank(b.card) || a.i - b.i).map((x) => x.card);
}

export const batchItems = (card) => card.groups.flatMap((g) => g.items);

// 批量卡一样算一件，和左边「待处理」里的数法一致
export const countCards = (cards) => cards.reduce((n, c) => n + (c.type === "batch" ? batchItems(c).length : 1), 0);

// 作者在这张卡上填到一半的东西。收起、换到下一张再回来都还在
export function newDraft(card) {
  return {
    own: "",
    reason: "",
    off: {}, // 批量卡里去掉勾的
    notes: {}, // 批量卡里对哪一样写了什么意见
    byAi: {}, // 开推卡上 AI 替他填的几格
    value: card.input?.value || "",
    push: card.push ? { origin: card.push.origin || "", ending: card.push.ending || "", until: card.push.stop_at ? "event" : card.push.steps ? "steps" : "end", steps: card.push.steps || 5, stop_at: card.push.stop_at || "", pace: "", mode: card.push.mode || "ask" } : null,
  };
}

// 开推还缺哪一样；都齐了是空串
export function pushMissing(card, push) {
  if (!push.origin.trim()) return "origin";
  if (!push.ending.trim()) return "ending";
  if (push.until === "event" && !push.stop_at.trim()) return "stopAt";
  if (push.until === "steps" && !(Number.isInteger(push.steps) && push.steps > 0)) return "steps";
  if (card.push.needs_pace && !push.pace) return "pace";
  return "";
}
