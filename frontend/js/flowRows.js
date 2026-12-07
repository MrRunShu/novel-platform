// 把聊天消息整理成"要画的东西"：回答过就过去了的卡（问题卡、确认卡）各折成一条细行，其余消息原样保留。行只用来看历史；等回答的卡仍是卡。
// 返回项：
//   {key, kind:'msg', m}                 一条普通消息
//   {key, kind:'trail', rows:[row]}      连续的一段细行
// row：{key, state:'done'|'skip', no, title, summary, qa:[{q,a}]}
//   done 已回答（深绿✓）、skip 没回答或点了次按钮（空心灰点）；q 为空的 qa 只显示 a（确认卡的说明）

const joinAnswer = ({ choices = [], text = "" } = {}) => [...choices, text].filter(Boolean).join("、");

// 问题卡：行文"问题标题 · 已回答"
function questionRow(m) {
  const { card } = m.payload;
  const qa = card.questions.map((q) => ({ q: q.question, a: joinAnswer(m.reply.answers?.[q.id]) }));
  const given = qa.filter((x) => x.a).length;
  return {
    key: `card-${m.id}`,
    state: given ? "done" : "skip",
    no: "",
    title: card.questions[0].header || card.questions[0].question,
    summary: given > 1 ? `回答了 ${given} 个问题` : given ? "已回答" : "已跳过",
    qa: qa.map((x) => ({ ...x, a: x.a || "跳过" })),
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
    qa: [{ q: "", a: payload.text }],
  };
}

// 还在等回答、能点的卡：后端还停在它上面，只有回答它或直接说话（见 chatSession.send）才算过去
export const liveCards = (messages) => messages.filter((m) => m.kind === "card" && m.reply === null);

export function chatItems(messages) {
  const items = [];
  for (const m of messages) {
    if (m.kind !== "card" || m.reply === null) {
      items.push({ key: m.id, kind: "msg", m });
      continue;
    }
    const row = m.payload.type === "confirm" ? confirmRow(m) : questionRow(m);
    const last = items[items.length - 1];
    if (last?.kind === "trail") last.rows.push(row);
    else items.push({ key: `trail-${row.key}`, kind: "trail", rows: [row] });
  }
  return items;
}
