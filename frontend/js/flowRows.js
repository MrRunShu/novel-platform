import { DIRECTIONS, LABELS, LINES } from "./labels.js";
import { passedKeys } from "./passedCards.js";

// 把聊天消息整理成"要画的东西"。一条规则管所有的卡，没有例外：过去了的卡不再画成卡，变成一段灰色文字（原来说了什么、有哪些选项）。
// "过去了"：聊天问题卡、确认卡是回答过，或作者没回答就直接说话；其余的卡（建议卡、卷纲建议、方向卡、新线、能力与规则、
// 卡上的问题、写完或出错停下的写章状态卡，以及采纳、拒绝后留在聊天里的那张）是作者一发话。
// 后一类的记录 {key, title, lines} 记在那句话上（passed，后端存进聊天记录、原样还回来），画在那句话前面；记过的 key 不再画成卡。
// key 认的是"AI 给的这一份"：AI 重新给了一份就变，作者自己改里面的字不变。
// 返回项：
//   {key, kind:'msg', m}                 一条普通消息
//   {key, kind:'trail', rows:[row]}      连续的一段过去了的卡
// row：{key, title, lines:[string]}

const joinAnswer = ({ choices = [], text = "" } = {}) => [...choices, text].filter(Boolean).join("、");

const choicesLine = (...names) => `选项：${names.join(" / ")}`;
const S = LABELS.suggest;
// 末尾的卡按种类取：认哪几样（id）、记录的标题和内容
const PASSABLE = {
  card: (c) => ({
    id: [c.card_id, c.planned_at],
    title: `《${c.title}》`,
    lines: [c.one_line, ...c.chapters.map((task, i) => `${S.chapterNo(i + 1)} ${task}`), c.endpoint && S.endpoint(c.endpoint), choicesLine(S.accept, S.reject)],
  }),
  outline: (c) => ({
    id: [c.key, c.one_line, c.points, c.direction],
    title: DIRECTIONS.outlineName,
    lines: [c.one_line, ...c.points, c.direction && DIRECTIONS.direction(c.direction.title), choicesLine(S.accept, S.reject)],
  }),
  lines: (c) => ({ id: [c.key], title: c.name, lines: [c.one_line, LINES.suggestLine.act(c.act), choicesLine(S.accept, S.reject)] }),
  directions: (c) => ({
    id: [c.key, c.options],
    title: DIRECTIONS.heading,
    lines: [...c.options.map((o) => `${o.title}：${o.desc}`), choicesLine(DIRECTIONS.pick, DIRECTIONS.none)],
  }),
  abilities: (c) => ({ id: [c.created, c.one_line], title: c.name, lines: [c.one_line, ...c.points, choicesLine(S.accept, S.reject)] }),
  questions: (c) => ({ id: [c.card_id, c.questions.map((q) => q.q)], title: LABELS.qcard.title, lines: c.questions.map((q) => (q.a ? `${q.q}：${q.a}` : q.q)) }),
  run: (c) => ({ id: [c.at], title: c.title, lines: [c.sub, c.message, c.phase === "done" && choicesLine(LABELS.run.result)] }), // at：这一次是什么时候停下的
};

// 只用来认"是不是同一份"，撞了也只是少收或多收一张卡
const hash = (text) => [...text].reduce((h, ch) => (Math.imul(h, 31) + ch.codePointAt(0)) | 0, 0);

// 长度上限和后端入口（api/stream.py 的 PassedIn）一致：超了会让整句话发不出去
export function recordOf(card) {
  const { id, title, lines } = PASSABLE[card.kind](card);
  lines.push({ accepted: S.adoptedTag, rejected: S.rejectedTag }[card.phase]);
  return { key: `${card.kind}:${hash(JSON.stringify(id))}`, title: title.slice(0, 300), lines: lines.filter(Boolean).slice(0, 80).map((l) => l.slice(0, 2000)) };
}

// 返回"这个 key 的卡还该不该画成卡"
export function stillLive(messages, novelId) {
  const seen = passedKeys(novelId);
  messages.forEach((m) => m.passed?.forEach((p) => seen.add(p.key)));
  return (key) => !seen.has(key);
}

// 问题卡：每题一行问题、一行回答（没回答的带上原来的选项）
function questionRow(m) {
  const { card } = m.payload;
  const lines = card.questions.flatMap((q) => {
    const answer = joinAnswer(m.reply.answers?.[q.id]);
    const options = q.options?.length ? choicesLine(...q.options.map((o) => o.label)) : "";
    return [q.question, answer ? `回答：${answer}` : [options, "没回答"].filter(Boolean).join("；")];
  });
  return { key: `card-${m.id}`, title: card.questions[0].header || "问题", lines };
}

// 确认卡：说明、两个按钮上的字、点了哪个
function confirmRow(m) {
  const { payload, reply } = m;
  const choices = choicesLine(...[payload.primary, payload.secondary].filter(Boolean).map((b) => b.label));
  return { key: `card-${m.id}`, title: "下一步", lines: [payload.text, choices, payload[reply] ? `选了：${payload[reply].label}` : "没回答"] };
}

// 还在等回答、能点的卡：后端还停在它上面，只有回答它或直接说话（见 chatSession.send）才算过去
export const liveCards = (messages) => messages.filter((m) => m.kind === "card" && m.reply === null);

// live：stillLive 的返回。采纳、拒绝后的那张卡（kind: "suggest"）过去了就不画，文字在那句话的记录里
export function chatItems(messages, live) {
  const items = [];
  const fold = (row) => {
    const last = items[items.length - 1];
    if (last?.kind === "trail") last.rows.push(row);
    else items.push({ key: `trail-${row.key}`, kind: "trail", rows: [row] });
  };
  for (const m of messages) {
    if (m.kind === "card" && m.reply !== null) fold(m.payload.type === "confirm" ? confirmRow(m) : questionRow(m));
    else if (m.kind !== "suggest" || live(recordOf(m.item).key)) {
      m.passed?.forEach((record, i) => fold({ key: `passed-${m.id}-${i}`, title: record.title, lines: record.lines }));
      items.push({ key: m.id, kind: "msg", m });
    }
  }
  return items;
}
