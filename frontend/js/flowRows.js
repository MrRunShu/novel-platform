import { DIRECTIONS, LABELS, LINES } from "./labels.js";

// 把聊天消息整理成"要画的东西"：过去了的卡各折成一条灰色细行，其余消息原样保留。行只用来看历史；还在等作者的仍是卡。
// "过去了"有两种，规则都只在这里：
// 一、聊天问题卡、确认卡：回答过，或作者没回答就直接说话了。
// 二、聊天末尾的待处理卡（建议卡、方向卡、能力与规则、卡上的问题）：作者一发话就过去。记录 {key, title, lines}
//    记在那句话上（passed，后端存进聊天记录、原样还回来），画在那句话前面；记过的 key 不再画在末尾（stillLive）。
//    key 认的是"AI 给的这一份"：AI 重新给了一份就变，作者自己改里面的字不变。
//    发话时 card.page 为假（中间页面上没有另一份可操作）的不记（见 ChatPanel.send），留在末尾能点；记过的不再回来。
// 返回项：
//   {key, kind:'msg', m}                 一条普通消息
//   {key, kind:'trail', rows:[row]}      连续的一段细行
// row：{key, state:'done'|'skip', no, title, summary, qa:[{q,a}]}
//   done 已回答（深绿✓）、skip 没回答或点了次按钮（空心灰点）；q 为空的 qa 只显示 a（确认卡的说明）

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
  lines: (c) => ({ id: [c.key], title: c.name, lines: [c.one_line, LINES.suggestLine.act(c.act), choicesLine(S.accept, S.reject)] }),
  directions: (c) => ({
    id: [c.key, c.options],
    title: DIRECTIONS.heading,
    lines: [...c.options.map((o) => `${o.title}：${o.desc}`), choicesLine(DIRECTIONS.pick, DIRECTIONS.none)],
  }),
  abilities: (c) => ({ id: [c.created, c.one_line], title: c.name, lines: [c.one_line, ...c.points, choicesLine(S.accept, S.reject)] }),
  questions: (c) => ({ id: [c.card_id, c.questions.map((q) => q.q)], title: LABELS.qcard.title, lines: c.questions.map((q) => (q.a ? `${q.q}：${q.a}` : q.q)) }),
};

// 只用来认"是不是同一份"，撞了也只是少收或多收一张卡
const hash = (text) => [...text].reduce((h, ch) => (Math.imul(h, 31) + ch.codePointAt(0)) | 0, 0);

// 长度上限和后端入口（api/stream.py 的 PassedIn）一致：超了会让整句话发不出去
export function recordOf(card) {
  const { id, title, lines } = PASSABLE[card.kind](card);
  return { key: `${card.kind}:${hash(JSON.stringify(id))}`, title: title.slice(0, 300), lines: lines.filter(Boolean).slice(0, 80).map((l) => l.slice(0, 2000)) };
}

// 返回"这张末尾的卡还该不该画"
export function stillLive(messages) {
  const seen = new Set(messages.flatMap((m) => m.passed?.map((p) => p.key) ?? []));
  return (card) => !seen.has(recordOf(card).key);
}

const passedRow = (m, record, i) => ({ key: `passed-${m.id}-${i}`, state: "skip", no: "", title: record.title, summary: "", qa: record.lines.map((a) => ({ q: "", a })) });

// 问题卡：行文"问题标题 · 已回答"
function questionRow(m) {
  const { card } = m.payload;
  const qa = card.questions.map((q) => ({ q: q.question, a: joinAnswer(m.reply.answers?.[q.id]), options: q.options ?? [] }));
  const given = qa.filter((x) => x.a).length;
  return {
    key: `card-${m.id}`,
    state: given ? "done" : "skip",
    no: "",
    title: card.questions[0].header || card.questions[0].question,
    summary: given > 1 ? `回答了 ${given} 个问题` : given ? "已回答" : "已跳过",
    qa: qa.map((x) => ({ q: x.q, a: x.a || [x.options.length && choicesLine(...x.options.map((o) => o.label)), "跳过"].filter(Boolean).join("；") })),
  };
}

// 确认卡："下一步 · 按钮文字"；点主按钮是深绿✓，点次按钮或没回答是空心灰点
function confirmRow(m) {
  const { payload, reply } = m;
  return {
    key: `card-${m.id}`,
    state: reply === "primary" ? "done" : "skip",
    no: "下一步",
    title: payload[reply]?.label ?? "没回答",
    summary: "",
    qa: [{ q: "", a: payload.text }, ...(payload[reply] ? [] : [{ q: "", a: choicesLine(...[payload.primary, payload.secondary].filter(Boolean).map((b) => b.label)) }])],
  };
}

// 还在等回答、能点的卡：后端还停在它上面，只有回答它或直接说话（见 chatSession.send）才算过去
export const liveCards = (messages) => messages.filter((m) => m.kind === "card" && m.reply === null);

export function chatItems(messages) {
  const items = [];
  const fold = (row) => {
    const last = items[items.length - 1];
    if (last?.kind === "trail") last.rows.push(row);
    else items.push({ key: `trail-${row.key}`, kind: "trail", rows: [row] });
  };
  for (const m of messages) {
    if (m.kind === "card" && m.reply !== null) fold(m.payload.type === "confirm" ? confirmRow(m) : questionRow(m));
    else {
      m.passed?.forEach((record, i) => fold(passedRow(m, record, i)));
      items.push({ key: m.id, kind: "msg", m });
    }
  }
  return items;
}
