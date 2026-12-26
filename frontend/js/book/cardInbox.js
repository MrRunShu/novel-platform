// 一张故事卡上等作者处理的：停下来问的、出错停住的、等采纳的分章方案、查出来的问题。
// 左边「待处理」和右边那张卡用同一份（形状见接线对照 0.3），作者怎么答的在 cardActions.js。全是纯函数。
import { COMMON } from "../labels/base.js";
import { refOf } from "../ui/refs.js";
import { INBOX } from "./labels.js";

const GROUP = { 人物: "person", 故事线: "line" }; // 其余种类都是设定

function pushQuestion(q) {
  if (q.about === "ingest") {
    const groups = Object.entries(Object.groupBy(q.items, (x) => GROUP[x.kind] || "setting"));
    const toItem = (x) => ({ id: x.ref, name: x.name, text: x.text });
    return { id: q.id, from: "push", kind: "new", type: "batch", title: q.title, groups: groups.map(([kind, items]) => ({ kind, items: items.map(toItem) })) };
  }
  const adds = (q.adds || []).map((x) => INBOX.adds(x.kind, x.name, x.text));
  const body = [q.body, q.suggestion && INBOX.suggestion(q.suggestion), ...adds].filter(Boolean).join("\n");
  return { id: q.id, from: "push", kind: q.about === "issue" ? "issue" : "decision", type: "question", title: q.title, body, link: q.link, options: q.options, free_text: q.free_text, skippable: q.skippable };
}

// 停在半路的活：推演停了、分章停了、哪件出错了都能接着。写章停了由底条的「继续生成」接着，这里只说出错的
function broken(job, unfinished) {
  const halted = job.state === "stopped" || job.state === "interrupted";
  if (job.state !== "failed" && !(halted && (job.kind === "plan" || (job.kind === "push" && unfinished)))) return null;
  const card = { id: job.id, from: "job", body: job.error, yes: COMMON.resume, no: COMMON.dismiss };
  if (halted) return { ...card, kind: "decision", type: "confirm", title: INBOX.halted(job.label) };
  return { ...card, kind: "error", type: "error", title: INBOX.failed(job.label) };
}

function planCard(plan) {
  const text = (c) => [c.title, c.story].filter(Boolean).join("：");
  return {
    id: "plan",
    from: "plan",
    kind: "decision",
    type: "proposal",
    title: INBOX.plan(plan.chapters.length, plan.replaced.length),
    body: [plan.stale && INBOX.stale, ...plan.notes].filter(Boolean).join("\n"),
    details: plan.chapters.map((c, i) => ({ label: INBOX.span(i + 1, c.first, c.last), text: text(c) })),
  };
}

const issueCard = (x) => ({
  id: x.id,
  from: "issue",
  kind: x.weak ? "tip" : "issue",
  type: "question",
  title: x.text,
  body: [x.quote && INBOX.quote(x.quote), x.suggestion && INBOX.suggestion(x.suggestion)].filter(Boolean).join("\n"),
  link: x.step_id ? refOf("step", x.step_id) : "",
  options: INBOX.issue.filter((o) => x.step_id || o.key !== "fix"),
});

export function toInbox({ route, push, plan }, job) {
  const question = job?.state === "waiting" ? job.detail.question : null;
  const halted = job && broken(job, push.run?.unfinished);
  // 正停下来问的那个问题，不在下面再列一遍
  const others = route.issues.filter((x) => !(question?.about === "issue" && question.body === x.text));
  return [question && pushQuestion(question), halted, plan?.state === "ready" && planCard(plan), ...others.map(issueCard)].filter(Boolean);
}

// 开推的小卡
export const toPushCard = ({ aims }) => ({
  id: "push",
  from: "start",
  type: "push",
  title: INBOX.push,
  push: { origin: aims.opening, ending: aims.endpoint, needs_pace: !aims.pace },
});
