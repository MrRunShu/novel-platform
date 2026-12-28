// AI 正照他的话在做、做好以后要他看的那件活 → 聊天栏里的一张卡（chatpanel/WorkCard.js）。纯函数。
import { FILLING, FIXING } from "./labels.js";

const RUNNING = "running";
// 从空框起草的两种：做好以前卡上没有别的摆着。有摆着的，那张卡自己写着在等什么
const ACTS = ["brief", "chapter"];

function filling({ detail, owner_id: cardId }, items) {
  if (!ACTS.includes(detail.act) || items.some((x) => x.draft && x.card_id === cardId)) return null;
  const { picked, edits } = detail.given || {};
  return { tab: FILLING.tab, label: FILLING.label, said: picked?.own || edits?.own || "", doing: FILLING[detail.act], rows: [] };
}
/**
 * 正在改正文的哪几处 [{ chapter_id, index, what, state }]。还没认出来以前，先是他点了名的那几段。
 * 改的时候不一定报得出改到哪一处了：一处都没有动静，就都算正在改，不写成「等着」像卡住了。
 */
export function placesOf({ detail, step }) {
  const { places = [], notes } = detail;
  if (!places.length) return notes.filter((x) => x.index != null).map((x) => ({ ...x, what: x.text, state: "doing" }));
  return step === "revising" && places.every((x) => x.state === "waiting") ? places.map((x) => ({ ...x, state: "doing" })) : places;
}
// 审核里点「解决」的几处不占地方：改好了会自己摆出来
function fixing(job) {
  const { detail, step } = job;
  if (detail.notes.some((x) => x.issue_id)) return null;
  const rows = (detail.places || []).length ? placesOf(job).map((x) => ({ text: x.what, state: x.state })) : [];
  const doing = step === "revising" && rows.length ? "" : FIXING[step] || FIXING.finding;
  return { tab: FIXING.tab, label: FIXING.label, said: detail.notes.map((x) => x.text).join("\n"), doing, rows };
}
const MAKE = { outline: filling, rework: fixing };

// job 是占着这张故事卡的活，items 是待处理。没有要摆的是 null；多一格 job 是哪件活，停的时候用
export function workCard(job, items) {
  const made = job?.state === RUNNING && MAKE[job.kind]?.(job, items);
  return made ? { id: `work:${job.id}`, type: "work", card_id: job.owner_id, title: "", canWait: true, ...made } : null;
}
