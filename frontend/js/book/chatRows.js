// 一个对话：后端记下的每一条 → 聊天记录里的一行（形状见 chatpanel/ChatLog.js 用到的各种行）。全是纯函数。
import { refType } from "../ui/refs.js";
import { CHAT } from "./labels.js";

const PLACES = ["card", "volume", "stage", "step", "chapter", "read", "line", "seed", "entry", "person", "system", "kind", "template", "blend", "inbox", "page"];
const linkOf = (ref) => (ref && PLACES.includes(refType(ref)) ? ref : "");

// written 是写好了的那一章，chapters 是一次写好的几章，见 chatpanel/WrittenChapter.js
const reportRow = ({ title, body, link, sections = [], skills = [], next, change_id, undone, written, chapters }) => ({
  kind: "report", title, body, link: linkOf(link), sections, skills, change_id: change_id || written?.change_id, undone, written, chapters, step: next, next: next && { text: next.text, action: next.label },
});

const EVENTS = {
  changed: ({ summary, ref, change_id, undone }) => ({ kind: "change", text: summary, link: linkOf(ref), change_id, undone }),
  started: ({ label }) => ({ kind: "done", mark: "yes", text: CHAT.started(label) }),
  skill_read: ({ names }) => ({ kind: "hint", text: CHAT.skills(names) }),
  skill_used: ({ names }) => ({ kind: "skills", names }), // 不占一行，写在回话下面，见 skillsUsed
  skill_off: ({ names, why }) => ({ kind: "hint", text: CHAT.skillOff(names, why), off: names }),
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

export function toRow({ role, event, data, text, quote, uuid, chosen_skills: skills = [] }) {
  if (role === "user") return { kind: "author", text, quote: quote?.text, skills, uuid, can: ["rewind", "fork"] };
  if (role === "notice") return { kind: "notice", text, uuid, can: ["rewind", "fork"] };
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

/**
 * 每一次回话用上了哪几个 Skill：Map（写在哪一行下面 → 名字）。他打「/」指定的，和 AI 自己取来看的，都算；后来用不了的不算。
 * 写在这一次最后一句回话下面；AI 一句话没说就写在它做的最后一件事下面。talking 是最后一次还没说完，先不写。
 */
export function skillsUsed(rows, talking) {
  const out = new Map();
  let turn = null;
  function close() {
    const last = turn && (turn.rows.findLast((r) => r.kind === "ai") || turn.rows.at(-1));
    const names = turn && [...new Set([...turn.told, ...turn.names])];
    if (last && names.length) out.set(last.id, names);
  }
  for (const row of rows) {
    if (row.kind === "author") {
      close();
      turn = { names: new Set((row.skills || []).map((x) => x.name)), told: [], rows: [] };
    } else if (row.kind === "notice") {
      close();
      turn = { names: new Set(), told: [], rows: [] };
    } else if (row.kind === "skills") row.names.forEach((x) => turn?.names.add(x));
    else {
      row.off?.forEach((x) => turn?.names.delete(x));
      if (row.kind === "ai" && turn) turn.told = [...turn.names]; // 说这句话时用着的；以后才停用的，不改口
      if (row.kind !== "error") turn?.rows.push(row);
    }
  }
  if (!talking) close();
  return out;
}

// 摆出来还没答的那张确认卡：后面没有他再说的话，也没有办完的事
export function waitingCard(rows) {
  const last = rows.findLast((r) => ["author", "done", "report", "card"].includes(r.kind));
  return last?.kind === "card" ? last.card : null;
}
