// 一张故事卡：后端给的几份（卡、路线图、正在干的活）→ 故事卡页要的样子（形状见 cardpage/CardPage.js）。全是纯函数。
import { refType } from "../ui/refs.js";
import { placesOf } from "./workCard.js";

const isDone = (c) => c.status === "done";
const STATUS = { planned: "none", partial: "half", done: "done" };
const RUNS = ["running", "waiting"];

// ---- AI 正在干的活 ----

// 后端说的步子 → labels/base.js 的 PHASES；没列的后半句不写
const PHASE = {
  push: { thinking: "event", event: "event", result: "result", review: "review", checking: "checking", naming: "naming", writing: "recap" },
  write: { preparing: "thinking", thinking: "thinking", writing: "writing", checking: "checking", revising: "revising", updating: "updating" },
  update: { checking: "checking", revising: "revising", updating: "updating" },
  rework: { revising: "revising", checking: "checking" },
};
const KINDS = { rework: "notes" };

export function toRun(job) {
  if (!job || !RUNS.includes(job.state)) return null;
  const { detail, kind, id, state, step } = job;
  const run = { id, kind: KINDS[kind] || kind, state, step, phase: PHASE[kind]?.[step] || "", n: detail.n || detail.position || detail.notes?.length || 1, of: detail.of, act: detail.act };
  if (kind !== "write") return run;
  const many = detail.todo.length > 1 || detail.rest;
  const [now] = detail.todo;
  return { ...run, kind: many ? "write_many" : now?.mode === "rewrite" ? "rewrite" : "write", n: detail.position || 1, of: detail.total };
}

// ---- 卷纲页那张旧画法的路线图上的一步 ----

const headOf = (ref) => (refType(ref) === "person" ? "人物" : "设定");
const toCapsule = ({ ref, name }) => ({ ref, name, head: headOf(ref) });

function toResult({ done, result, situation, situation_good: good }) {
  if (done === null) return null;
  return { ok: done, text: result, tone: situation ? (good ? "good" : "bad") : null, extra: situation };
}

function toStep(s, chapters) {
  const own = chapters.filter((c) => c.stepIds.includes(s.id));
  const natural = s.natural && !s.natural_ok;
  return {
    id: s.id,
    stageId: s.stage_id,
    event: s.event,
    eventShort: s.event_short,
    choiceShort: "",
    choice: s.choice,
    options: s.options.map((o) => o.text),
    result: toResult(s),
    lineId: s.line_id || "",
    extraLineIds: s.relations.map((r) => r.line_id),
    written: chapters.length ? own.length > 0 && own.every(isDone) : null,
    pending: s.options.length > 0 && !s.choice,
    mark: natural ? "natural" : "",
    why: natural ? [s.natural] : [],
    outOfDate: own.some((c) => c.outOfDate && c.status !== "none"),
    refs: s.new.map(toCapsule),
  };
}

const toChapter = (c, i) => ({ id: c.id, no: c.no || i + 1, title: c.title, story: c.story, status: STATUS[c.status], stepIds: c.step_ids, outOfDate: c.out_of_date });

/**
 * card、route 是后端的两份，job 是占着这张卡或最近一次的活，nodes 是全书的卡按先后（shapes.js 的 cardNodes）；
 * inbox 是这张卡的待处理（inbox.js 的 toItem），boxed 是定这一章的空框正摆着。返回的都是 CardPage 的同名输入。
 */
export function toCardPage({ card, route }, { job, nodes, bookName, inbox = [], boxed = false }) {
  const at = nodes.findIndex((n) => n.id === card.id);
  const running = job?.state === "running";
  const busy = RUNS.includes(job?.state);
  return {
    route,
    busy,
    doing: busy ? job.label || "" : "",
    writing: (running && job.kind === "write" && job.detail.chapter_id) || "",
    revising: running && job.kind === "rework" ? job.detail.notes : [],
    broken: job?.state === "failed" ? job.error : inbox.find((x) => x.id.startsWith("job:"))?.body || "",
    places: running && job.kind === "rework" ? placesOf(job) : [],
    draft: toDraft(inbox, boxed),
    cards: nodes.map((n) => ({ id: n.id, name: n.name || n.label })),
    card: {
      id: card.id,
      name: card.title,
      label: nodes[at]?.label,
      bookName,
      premise: card.core,
      scenes: (card.scenes || []).map((s) => ({ text: s.text, used: !!s.used_in })),
      prevId: nodes[at - 1]?.id || "",
      nextId: nodes[at + 1]?.id || "",
      canPromote: !card.volume_id && !card.pending && !busy && route.steps.length > 0,
      finished: card.finished,
      firstNo: nodes.slice(0, at).reduce((n, c) => n + c.planned_chapters, 1),
    },
  };
}

// 右边正摆着的那份草稿，图照它撑开。给已经定下的阶段加转折点不算：图不用动
function toDraft(inbox, boxed) {
  const idea = inbox.find((x) => x.draft)?.draft;
  if (boxed || idea?.kind === "brief") return { kind: "chapter", name: "" };
  if (!idea || (idea.kind === "stage" && idea.stage)) return null;
  return { kind: idea.kind, name: (idea.kind === "stage" && idea.body.name) || "" };
}

// ---- 看一章 ----

// 动笔前的打算、查出的毛病、改了哪几处、用到的技巧（skills）、用上了作者装的哪几个 Skill（own：写、查、改的时候都算）；作者手写的章没有
function toProcess({ thought = "", rounds = [], skills: writing = [], check_skills: checking = {} }, skills = [], phase = null) {
  const own = [...new Set([...writing, ...Object.values(checking).flat(), ...rounds.flatMap((r) => r.user_skills || [])])];
  if (!phase && !thought && !rounds.length && !own.length) return null;
  const said = ({ quote, text }) => (quote ? `「${quote}」${text}` : text);
  return {
    phase,
    skills,
    own,
    thought: thought.split(/\n+/).filter(Boolean),
    found: rounds.flatMap((r) => r.problems.map(said)),
    changed: rounds.flatMap((r) => r.edits.map(({ before, after }) => ({ before, after }))),
  };
}

const DOING = { ...PHASE.write, updating: "checking" }; // 这一页上，更新设定也写成在检查
// 正在写的这一章，正文用事件流里逐字来的那份；写之前、写之后用库里的
export function toChapterDetail(chapter, material, job, live) {
  const writing = job?.kind === "write" && job.state === "running" && job.detail.chapter_id === chapter.id;
  const streaming = writing && live?.chapter_id === chapter.id;
  return {
    chapterId: chapter.id,
    text: streaming ? live.text : chapter.body,
    process: writing ? toProcess({ thought: job.detail.thought, skills: job.detail.skills }, [], DOING[job.step] || "thinking") : toProcess(material.work, material.techniques),
  };
}

// ---- 一卷 ----

export const toVolume = (volume, toLine, nameOf) => ({
  ...volume,
  label: nameOf(volume.id),
  lines: volume.lines.map(toLine),
  cards: volume.cards.map((c) => {
    const chapters = c.chapter_list.map(toChapter);
    return { ...c, label: nameOf(c.id), steps: c.steps.map((s) => toStep(s, chapters)) };
  }),
});
