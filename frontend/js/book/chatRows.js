// 一个对话：后端记下的每一条 → 聊天记录里的一行（形状见 chatpanel/ChatLog.js 用到的各种行）。全是纯函数。
import { refType } from "../ui/refs.js";
import { CHAT } from "./labels.js";

const PLACES = ["card", "volume", "stage", "step", "chapter", "read", "line", "seed", "entry", "person", "system", "kind", "template", "blend", "inbox", "page"];
const linkOf = (ref) => (ref && PLACES.includes(refType(ref)) ? ref : "");

const reportRow = ({ title, body, link, sections = [], next, change_id, undone }) => ({
  kind: "report", title, body, link: linkOf(link), sections, change_id, undone, step: next, next: next && { text: next.text, action: next.label },
});

const EVENTS = {
  changed: ({ summary, ref, change_id, undone }) => ({ kind: "change", text: summary, link: linkOf(ref), change_id, undone }),
  started: ({ label }) => ({ kind: "done", mark: "yes", text: CHAT.started(label) }),
  skill_read: ({ names }) => ({ kind: "hint", text: CHAT.skills(names) }),
  asked: ({ title, answer }) => ({ kind: "done", mark: answer ? "yes" : "no", text: title, answer: answer || CHAT.unanswered }),
  done: ({ title, answer, declined, link, change_id, undone, reask }) => ({ kind: "done", mark: declined ? "no" : "yes", text: title, answer, link: linkOf(link), change_id, undone, reask }),
  rule: ({ text }) => ({ kind: "done", mark: "yes", text }),
  // 审完一段的结果卡自成一种：它在后台审完才来，不能把写章那份交代当成旧的收起来，也不能把等他确认的卡挤掉
  report: ({ review, ...said }) => (review ? { kind: "review", title: said.title, body: said.body, link: linkOf(said.link), review } : reportRow(said)),
  stopped: () => ({ kind: "hint", text: CHAT.stopped }),
  context_summarized: () => ({ kind: "hint", text: CHAT.summarized }),
  // 等他确认的一张卡：不占一行，摆在输入框上面
  confirm: ({ card }) => ({ kind: "card", card }),
};

export function toRow({ role, event, data, text, quote, uuid }) {
  if (role === "user") return { kind: "author", text, quote: quote?.text, uuid, can: ["rewind", "fork"] };
  if (role === "assistant") return { kind: "ai", text, uuid };
  return EVENTS[event]?.(data) || null;
}

const same = (a, b) => a.kind === b.kind && JSON.stringify({ ...a, id: 0 }) === JSON.stringify({ ...b, id: 0 });

/**
 * 重读了一遍记录：没变的行还是原来那个对象，变了的沿用原来的 id，页面上就不会整段重画、重新闪一下。
 * 刚收到的行还没有 uuid，读回来的有：按先后一一对上。
 */
export function mergeRows(old, items, newId) {
  return items
    .map(toRow)
    .filter(Boolean)
    .map((row, i) => {
      const was = old[i];
      if (was?.kind !== row.kind) return { ...row, id: row.uuid || newId() };
      return same(was, row) ? was : { ...row, id: was.id };
    });
}

// 摆出来还没答的那张确认卡：后面没有他再说的话，也没有办完的事
export function waitingCard(rows) {
  const last = rows.findLast((r) => ["author", "done", "report", "card"].includes(r.kind));
  return last?.kind === "card" ? last.card : null;
}
