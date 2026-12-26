import { stepBody } from "./cardShapes.js";
import { SAID } from "./labels.js";
import { renameCard } from "./story.js";

const STAGE_CELLS = { leadIn: "lead_in", estChapters: "est_chapters" }; // 其余几格两边同名

/**
 * 故事卡页要改书的动作（形状见接线对照 0.5）→ 发给后端。
 * now() 给后端的 { card, route, push } 和 job；返回 perform(动作) => Promise，没做成就抛错。
 */
export function cardActions(book, cardId, now) {
  const url = `/cards/${cardId}`;
  const put = (path, body) => book.change("PUT", path, body);
  const post = (path, body = {}) => book.change("POST", path, body);
  const drop = (path, more) => book.change("DELETE", path, undefined, more);
  const mode = () => now().push.run?.mode || "ask"; // 上次开推时选的：中途问不问他
  const reroute = (body) => post(`${url}/push/reroute`, { mode: mode(), ...body });
  const write = (how) => ({ chapterId }) => post(`${url}/chapters/write`, { items: [{ mode: how, chapter_id: chapterId }] });
  const steps = () => now().route.steps;
  const draftHome = () => now().route.drafts.stages[0].draft_of;

  const editCard = ({ field, value }) => (field === "premise" ? put(`${url}/console`, { core: value }) : renameCard(book, cardId, value));
  const editStep = ({ stepId, field, value }) => put(`${url}/steps/${stepId}`, stepBody(field, value));
  const editStage = ({ stageId, field, value }) => put(`/stages/${stageId}`, { [STAGE_CELLS[field] || field]: value });

  // AI 停在这一步等他选：就是回答那个问题；已经不等了（停过、出过错），就照改走向办
  function pickOption({ stepId, index }) {
    const { job } = now();
    const asked = job?.state === "waiting" ? job.detail.question : null;
    if (asked?.about === "way" && asked.link === `step:${stepId}`) return post(`/inbox/ask:${asked.id}/act`, { key: asked.options[index].key });
    return reroute({ step_id: stepId, choice: steps().find((s) => s.id === stepId).options[index].text });
  }
  async function preview({ stepId, rejoinStepId }) {
    const next = steps().find((s, i, all) => all[i - 1]?.id === stepId);
    if (!next || next.id === rejoinStepId) return [];
    const { affected } = await book.get(`${url}/push/preview?step_id=${next.id}&rejoin_id=${rejoinStepId || ""}`);
    return affected.map((x) => x.text);
  }
  // 自然后果的变故：留着，或者从这一步起重想、接回下一步
  function markStep({ stepId, action }) {
    if (action === "keep") return put(`${url}/steps/${stepId}`, { natural_ok: true });
    const next = steps().find((s, i, all) => all[i - 1]?.id === stepId);
    return reroute({ step_id: stepId, rejoin_id: next?.id || "" });
  }
  // 分界线挪到哪一步前面：右边那一张从这一步起，到原来的最后一步
  function moveDivider({ stageId, beforeStepId }) {
    const last = steps().findLast((s) => s.stage_id === stageId).n;
    return post(`/stages/${stageId}/range`, { first: steps().find((s) => s.id === beforeStepId).n, last });
  }
  const saveStage = ({ stageId, premise }) => (stageId ? put(`/stages/${stageId}`, { premise }) : post(`${url}/stages`, { premise }));

  const actions = {
    "edit-card": editCard,
    "add-setting": ({ ref }) => post(`${url}/settings`, { ref }),
    // 步
    "add-step": ({ step }) => post(`${url}/steps`, step),
    "edit-step": editStep,
    "delete-step": ({ stepId }) => drop(`${url}/steps/${stepId}`),
    "mark-step": markStep,
    "pick-option": pickOption,
    repush: ({ stepId, choice, reason, rejoinStepId }) => reroute({ step_id: stepId, choice, why: reason, rejoin_id: rejoinStepId || "" }),
    "insert-event": ({ afterStepId, event, choice }) => {
      if (!afterStepId) throw new Error(SAID.noInsertFirst);
      return reroute({ step_id: afterStepId, event, choice });
    },
    "preview-repush": preview,
    "assign-line": ({ stepIds, lineId }) => post("/steps/line", { step_ids: stepIds, line_id: lineId }),
    "create-line": ({ stepIds, name, intro }) => post("/lines", { name, intro, step_ids: stepIds }),
    // 阶段卡
    "stage-save": saveStage,
    "stage-expand": ({ stageId, premise, ask = "" }) => post(`${url}/stages/expand`, { stage_id: stageId || "", premise, ask }),
    "delete-stage": ({ stageId }) => drop(`/stages/${stageId}`),
    "edit-draft-stage": editStage,
    "edit-draft-step": editStep,
    "draft-accept": () => post(`/stages/${draftHome()}/draft/accept`, { mode: mode() }),
    "draft-drop": () => drop(`/stages/${draftHome()}/draft`),
    "edit-stage": editStage,
    "stage-range": ({ stageId, first, last }) => post(`/stages/${stageId}/range`, { first, last }),
    "move-divider": moveDivider,
    "merge-stage": ({ stageId }) => post(`/stages/${stageId}/merge`),
    "split-stage": ({ stepId }) => post(`${url}/stages/split`, { step_id: stepId }),
    "group-stage": ({ stepIds }) => post(`${url}/stages/group`, { step_ids: stepIds }),
    "repush-stage": ({ stageId, keepLink }) => post(`/stages/${stageId}/repush`, { mode: mode(), keep_lead: keepLink }),
    "confirm-rewrite": ({ stageId }) => post(`/stages/${stageId}/confirm`),
    "stage-checked": ({ stageId }) => post(`/stages/${stageId}/settle`),
    // 章
    "plan-chapters": () => post(`${url}/chapter-plan`),
    "edit-chapter": ({ chapterId, field, value }) => put(`${url}/chapters/${chapterId}/outline`, { [field]: value }),
    "edit-paragraph": ({ chapterId, index, before, value }) => put(`${url}/paragraphs`, { edits: [{ chapter_id: chapterId, index, before, value }] }),
    "delete-chapter": ({ chapterId, done }) => drop(`${url}/chapters/${chapterId}`, { done }),
    "write-chapter": write("new"),
    "resume-chapter": write("continue"),
    "rewrite-chapter": write("rewrite"),
    stop: () => post(`/jobs/${now().job.id}/stop`),
  };
  return async (action) => actions[action.type](action);
}
