// 新开书走到要作者拿主意的地方，写成和「待处理」一样的卡。纯函数。opening 是 GET /opening 的返回。
import { OPENING } from "./labels.js";

const HALTED = ["paused", "stopped", "failed"];

export function toOpeningCards(opening) {
  if (!opening?.started) return [];
  const { state, card, asking, error } = opening;
  if (HALTED.includes(state)) return [{ id: "opening", from: "resume", type: "error", title: state === "failed" ? OPENING.failed : OPENING.halted, body: error }];
  if (state !== "asking") return [];
  if (card) return [{ ...card, from: "answer", label: OPENING.kind }];
  return [{ id: `ask:${asking}`, from: "said", type: "question", label: OPENING.kind, title: asking, options: [], free_text: true }];
}

export const handOverCard = { id: "hand-over", from: "mode", type: "confirm", label: OPENING.kind, title: OPENING.handOver, body: OPENING.handOverText, yes: OPENING.handYes, no: OPENING.handNo };

// 作者在卡上的回答 → 发给后端。返回后端新的现状
export function answerOpening(book, item, { key, text = "" }) {
  const post = (path, body) => book.change("POST", `/opening${path}`, body);
  if (item.from === "resume") return post("/resume");
  if (item.from === "said") return post("/said", { text });
  if (item.from === "mode") return key === "yes" ? book.change("PUT", "/opening/mode", { mode: "auto" }) : null;
  return post("/answer", { id: item.id, key, text });
}

// 从零开始：不照哪份模板。没开始的先开始，再替他答掉「想写什么样的世界」
export async function startFromScratch(book) {
  await book.opening.load();
  const now = book.opening.data.started ? book.opening.data : await book.change("POST", "/opening", {});
  const card = now.card?.options.some((o) => o.key === "scratch") && now.card;
  return card && book.change("POST", "/opening/answer", { id: card.id, key: "scratch" });
}
