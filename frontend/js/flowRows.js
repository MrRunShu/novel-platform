// 把聊天消息整理成"要画的东西"：回答过就过去了的卡折成细行，其余消息原样保留。行只用来看历史；等回答的卡仍是卡。
//   补完站的问题卡：按站（payload.station.task）合并成一行，行与行之间有串联线（linked）；
//   其他答过的卡（确认卡、起名卡、聊天 agent 的问题卡）：每张一行，不按站，没有站号和线。
// 哪张卡还活着（还能点）只在 liveCards 里定，画页面和重取历史（chatSession.reload）都用它。
//
// 返回项：
//   {key, kind:'msg', m}                 一条普通消息
//   {key, kind:'trail', rows:[row]}      连续的一段细行
// row：{key, state:'done'|'self'|'skip'|'writing', linked, no, title, summary, qa:[{q,a}]}
//   done 已回答（深绿✓）、self 剩下的交给 AI、skip 没回答或点了次按钮（空心灰点）、writing 请求进行中（note.live）；writing 不可展开
//   q 为空的 qa 只显示 a（确认卡的说明）

const joinAnswer = ({ choices = [], text = "" } = {}) => [...choices, text].filter(Boolean).join("、");

const isStationCard = (m) => m.kind === "card" && m.payload.type === "question" && !!m.payload.station;
// 折起来没回答的卡（reply.folded）不进历史：之后"继续"会为同一站放一张新卡
const isHistory = (m) => isStationCard(m) && m.reply !== null && !m.reply.folded;

function detailOf(card) {
  const { reply } = card;
  return card.payload.card.questions.map((q) => {
    if (reply.rest) return { q: q.question, a: "交给 AI 定", given: false };
    const a = joinAnswer(reply.answers?.[q.id]);
    return { q: q.question, a: a || "跳过", given: !!a };
  });
}

function stationRow(key, cards) {
  const { station } = cards[0].payload;
  const qa = cards.flatMap(detailOf);
  const given = qa.filter((x) => x.given).length;
  const self = !!cards[cards.length - 1].reply.rest;
  const summary = self ? "剩下的交给 AI 了" : given ? `回答了 ${given} 个问题` : "跳过了";
  return { key, state: self ? "self" : "done", linked: true, no: station.no, title: station.title, summary, qa };
}

const writingRow = (m) => ({ key: m.id, state: "writing", linked: true, no: m.station?.no ?? "", title: m.text, summary: "", qa: [] });

// 站外的问题卡：行文"问题标题 · 已回答"；卡自己能说怎么写（payload.fold(reply) → {title, summary, state}，起名卡用）
function questionRow(m) {
  const { card, fold } = m.payload;
  const { reply } = m;
  const qa = detailOf(m);
  const given = qa.filter((x) => x.given).length;
  const base = {
    title: card.questions[0].header || card.questions[0].question,
    summary: given > 1 ? `回答了 ${given} 个问题` : given ? "已回答" : "已跳过",
    state: given ? "done" : "skip",
  };
  return { key: `card-${m.id}`, linked: false, no: "", qa, ...base, ...fold?.(reply) };
}

// 确认卡："下一步 · 按钮文字"；点主按钮是深绿✓，点次按钮或被新卡挤掉没回答是空心灰点
function confirmRow(m, superseded) {
  const { payload, reply } = m;
  const clicked = superseded ? null : payload[reply];
  return {
    key: `card-${m.id}`,
    state: reply === "primary" ? "done" : "skip",
    linked: false,
    no: "下一步",
    title: clicked ? clicked.label : "没回答",
    summary: "",
    qa: [{ q: "", a: payload.text }],
  };
}

const isCard = (m) => m.kind === "card";
// 聊天 agent 弹的卡（后端停着等它的回答）；其余是页面自己放的（source: "flow"）
export const fromChat = (m) => m.payload.source !== "flow";

// 还在等回答、能点的卡。
//   聊天的卡：后端还停在它上面，页面后来放什么卡都不能把它挤掉；只有回答它或直接说话（见 chatSession.send）才算过去。
//   页面自己放的确认卡：只是个提议，后面又来了新卡（新卡后来答了也不复活），或它所指的事已经不成立（m.expired，如撤销了放出的点子卡），就折成"没回答"。
//   问题卡、候选卡：只在作者回答、跳过或直接说话时折起来（见 flowSession.fold、chatSession.send）。
export function liveCards(messages) {
  const lastCard = messages.findLastIndex(isCard);
  return messages.filter(
    (m, i) => isCard(m) && m.reply === null && (fromChat(m) || m.payload.type !== "confirm" || (!m.expired && i === lastCard)),
  );
}

export function chatItems(messages) {
  const byTask = new Map();
  for (const m of messages) {
    if (!isHistory(m)) continue;
    const task = m.payload.station.task;
    byTask.set(task, [...(byTask.get(task) ?? []), m]);
  }
  const live = new Set(liveCards(messages));

  const items = [];
  const push = (row) => {
    const last = items[items.length - 1];
    if (last?.kind === "trail") last.rows.push(row);
    else items.push({ key: `trail-${row.key}`, kind: "trail", rows: [row] });
  };
  const seen = new Set();
  messages.forEach((m) => {
    if (isHistory(m)) {
      const task = m.payload.station.task;
      if (seen.has(task)) return;
      seen.add(task);
      push(stationRow(`task-${m.id}`, byTask.get(task)));
    } else if (m.kind === "note" && m.live) push(writingRow(m));
    else if (isStationCard(m)) {
      if (m.reply === null) items.push({ key: m.id, kind: "msg", m });
    } else if (isCard(m) && m.payload.type === "confirm" && !live.has(m)) {
      push(confirmRow(m, m.reply === null));
    } else if (isCard(m) && m.reply !== null) push(questionRow(m));
    else items.push({ key: m.id, kind: "msg", m });
  });
  return items;
}
