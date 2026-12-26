import { SAID } from "./labels.js";
import { replaceParagraph, stepBody } from "./cardShapes.js";
import { renameCard } from "./story.js";

const PACE = { light: "轻松", tense: "紧张" };

/**
 * 故事卡页要改书的动作（形状见接线对照 0.5）→ 发给后端。
 * now() 给 { card, route, push }（后端的三份）、job 和 inbox；返回 perform(动作) => Promise，没做成就抛错。
 */
export function cardActions(book, cardId, now) {
  const url = `/cards/${cardId}`;
  const put = (path, body) => book.change("PUT", url + path, body);
  const post = (path, body = {}) => book.change("POST", url + path, body);
  const mode = () => now().push.run?.mode || "ask"; // 上次开推时选的：中途问不问他
  const reroute = (body) => post("/push/reroute", { mode: mode(), ...body });
  const write = (how) => ({ chapterId }) => post("/chapters/write", { items: [{ mode: how, chapter_id: chapterId }] });
  const question = () => (now().job?.state === "waiting" ? now().job.detail.question : null);

  const editCard = ({ field, value }) => (field === "premise" ? put("/console", { core: value }) : renameCard(book, cardId, value));
  async function editParagraph({ chapterId, index, before, value }) {
    const { title, body } = await book.get(`/chapters/${chapterId}`);
    return put(`/chapters/${chapterId}`, { title, body: replaceParagraph(body, index, before, value) });
  }
  // AI 停在这一步等他选：就是回答那个问题；已经不等了（停过、出过错），就照改走向办
  function pickOption({ stepId, index }) {
    const asked = question();
    if (asked?.about === "way" && asked.link === `step:${stepId}`) return post("/push/answer", { question_id: asked.id, key: asked.options[index].key });
    return reroute({ step_id: stepId, choice: now().route.steps.find((s) => s.id === stepId).options[index].text });
  }
  async function preview({ stepId, rejoinStepId }) {
    const next = now().route.steps.find((s, i, all) => all[i - 1]?.id === stepId);
    if (!next || next.id === rejoinStepId) return [];
    const { affected } = await book.get(`${url}/push/preview?step_id=${next.id}&rejoin_id=${rejoinStepId || ""}`);
    return affected.map((x) => x.text);
  }

  // ---- 处理「待处理」里的一件 ----

  const settle = {
    start: (_, { origin, ending, steps, pace, mode: how }) => post("/push", { mode: how, opening: origin, endpoint: ending, ...(steps && { steps }), ...(pace && { pace: PACE[pace] }) }),
    push: (item, answer) => post("/push/answer", { question_id: item.id, ...answer }),
    plan: (_, { key, reason = "" }) => (key === "yes" ? post("/chapter-plan/accept") : post("/chapter-plan/reject", { reason })),
    issue: (item, { key, text = "" }) => book.change("POST", `/issues/${item.id}/act`, { key, text, mode: mode() }),
    job(item, { key }) {
      if (key === "no") return book.change("DELETE", `/jobs/${item.id}`);
      return now().job.kind === "push" ? post("/push/resume") : book.change("POST", `/jobs/${item.id}/resume`);
    },
  };

  const actions = {
    "edit-card": editCard,
    "add-step": ({ step }) => post("/steps", step),
    "edit-step": ({ stepId, field, value }) => put(`/steps/${stepId}`, stepBody(field, value)),
    "delete-step": ({ stepId }) => book.change("DELETE", `${url}/steps/${stepId}`),
    "pick-option": pickOption,
    "edit-chapter": ({ chapterId, field, value }) => put(`/chapters/${chapterId}/outline`, { [field]: value }),
    "edit-paragraph": editParagraph,
    "delete-chapter": ({ chapterId, done }) => book.change("DELETE", `${url}/chapters/${chapterId}`, undefined, { done }),
    "plan-chapters": () => post("/chapter-plan"),
    "write-chapter": write("new"),
    "resume-chapter": write("continue"),
    "rewrite-chapter": write("rewrite"),
    repush: ({ stepId, choice, reason, rejoinStepId }) => reroute({ step_id: stepId, choice, why: reason, rejoin_id: rejoinStepId || "" }),
    "insert-event": ({ afterStepId, event, choice }) => {
      if (!afterStepId) throw new Error(SAID.noInsertFirst);
      return reroute({ step_id: afterStepId, event, choice });
    },
    "preview-repush": preview,
    stop: () => book.change("POST", `/jobs/${now().job.id}/stop`),
    inbox: ({ id, answer }) => {
      const item = now().inbox.find((x) => x.id === id);
      return settle[item.from](item, answer);
    },
  };
  return async (action) => actions[action.type](action);
}
