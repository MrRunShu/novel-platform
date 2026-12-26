// 一张故事卡：后端给的几份（卡、路线图、推演、分章方案、正在干的活）→ 故事卡页要的样子（形状见 cardpage/CardPage.js）。全是纯函数。
import { refType } from "../ui/refs.js";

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

// chapters 给了，写章时写的是全书第几章；没给是这张卡的第几章
export function toRun(job, chapters = []) {
  if (!job || !RUNS.includes(job.state)) return null;
  const { detail, kind, id, state, step } = job;
  const run = { id, kind: KINDS[kind] || kind, state, step, phase: PHASE[kind]?.[step] || "", n: detail.n || detail.position || detail.notes?.length || 1, of: detail.of };
  if (kind !== "write") return run;
  const many = detail.todo.length > 1 || detail.rest;
  const [now] = detail.todo;
  return { ...run, kind: many ? "write_many" : now?.mode === "rewrite" ? "rewrite" : "write", n: chapters.find((c) => c.id === detail.chapter_id)?.no || detail.position || 1, of: detail.total };
}

// ---- 路线图 ----

const headOf = (ref) => (refType(ref) === "person" ? "人物" : "设定");
const toCapsule = ({ ref, name }) => ({ ref, name, head: headOf(ref) });

function toResult({ done, result, situation, situation_good: good }) {
  if (done === null) return null;
  return { ok: done, text: result, tone: situation ? (good ? "good" : "bad") : null, extra: situation };
}

export function toStep(s, { affected = {}, chapters, run = null }) {
  const own = chapters.filter((c) => c.stepIds.includes(s.id));
  const pushing = run?.kind === "push" && run.state === "running";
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
    thinking: pushing && s.n === run.n,
    mark: affected[s.id] ? "affected" : s.natural && !s.natural_ok ? "natural" : "",
    why: affected[s.id] || (s.natural && !s.natural_ok ? [s.natural] : []),
    outOfDate: own.some((c) => c.outOfDate && c.status !== "none"),
    refs: s.new.map(toCapsule),
  };
}

const toStage = (g, steps, affected) => ({
  id: g.id,
  name: g.name,
  intro: g.intro,
  premise: g.premise,
  leadIn: g.lead_in,
  estChapters: g.est_chapters,
  rewritten: g.unconfirmed,
  needsCheck: steps.some((s) => s.stage_id === g.id && affected[s.id]),
  by: g.name && !g.touched.includes("name") ? "ai" : "",
});

export const toChapter = (c, i) => ({ id: c.id, no: c.no || i + 1, title: c.title, story: c.story, status: STATUS[c.status], stepIds: c.step_ids, outOfDate: c.out_of_date });

function phaseOf({ run, steps, chapters, waiting }) {
  if (run?.kind === "push") return "pushing";
  if (!steps.length && !chapters.length) return "empty";
  if (!chapters.length) return waiting ? "review" : "unplanned";
  if (chapters.every(isDone)) return "done";
  return chapters.some((c) => c.status !== "none") ? "writing" : "planned";
}

// 页头那份故事卡列表里只有树上的数，分不出推演到哪
const listPhase = (n) => ({ done: "done", half: "writing" })[n.state] || (n.planned_chapters ? "planned" : "");

/**
 * card、route、push 是后端的三份，job 是占着这张卡或最近一次的活，nodes 是全书的卡按先后（shapes.js 的 cardNodes）。
 * → { card, cards, stages, steps, chapters, run }，都是 CardPage 的同名输入。
 */
export function toCardPage({ card, route, push }, { job, nodes, bookName }) {
  const chapters = route.chapters.map(toChapter);
  const run = toRun(job, chapters);
  if (run) run.asks = push.run?.mode !== "auto";
  const steps = route.steps.map((s) => toStep(s, { affected: route.affected, chapters, run }));
  const at = nodes.findIndex((n) => n.id === card.id);
  const used = new Map([...route.added, ...route.steps.flatMap((s) => [...s.uses, ...s.new])].filter((x) => ["entry", "person"].includes(refType(x.ref))).map((x) => [x.ref, x]));
  return {
    run,
    steps,
    chapters,
    stages: route.stages.map((g) => toStage(g, route.steps, route.affected)),
    draft: toDraft(route, job),
    cards: nodes.map((n) => ({ id: n.id, name: n.name || n.label, phase: n.id === card.id ? phaseOf({ run, steps, chapters }) : listPhase(n) })),
    card: {
      id: card.id,
      name: card.title,
      label: nodes[at]?.label,
      bookName,
      premise: card.core,
      settings: [...used.values()].map(toCapsule),
      prevId: nodes[at - 1]?.id || "",
      nextId: nodes[at + 1]?.id || "",
      canPromote: !card.volume_id && !card.pending && !run && steps.length > 0,
      phase: phaseOf({ run, steps, chapters, waiting: route.issues.some((x) => !x.weak) }),
      origin: push.aims.opening,
      halfway: !!push.run?.unfinished,
    },
  };
}

// ---- 加一张阶段卡 ----

// 展开成的草稿，或者正在展开、没展开成的那段梗概；都没有是 null。forStage 是写着这段梗概的那一张，还没存过是空
function toDraft({ stages, drafts }, job) {
  const tried = job?.kind === "expand" ? job : null;
  if (tried?.state === "running") return { state: "expanding", premise: tried.detail.premise, forStage: tried.detail.stage_id, progress: 1 };
  const home = drafts.stages[0]?.draft_of;
  if (home) {
    const own = drafts.stages.filter((g) => g.draft_of === home);
    const stepsOf = (g) => drafts.steps.filter((s) => s.stage_id === g.id).map((s) => toStep(s, { chapters: [] }));
    return { state: "draft", premise: stages.find((g) => g.id === home)?.premise || "", forStage: home, stages: own.map((g) => ({ id: g.id, name: g.name, intro: g.intro, estChapters: g.est_chapters || 1, steps: stepsOf(g) })) };
  }
  if (!tried || tried.state === "done") return null;
  return { state: tried.state === "stopped" ? "idle" : "failed", premise: tried.detail.premise, forStage: tried.detail.stage_id, error: tried.error };
}

// ---- 看一章 ----

// 动笔前的打算、查出的毛病、改了哪几处；作者手写的章没有
function toProcess({ thought, rounds }, phase = null, interrupted = false) {
  if (!phase && !thought && !rounds.length) return null;
  const said = ({ quote, text }) => (quote ? `「${quote}」${text}` : text);
  return {
    phase,
    interrupted,
    thought: thought.split(/\n+/).filter(Boolean),
    wrote: "",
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
    interrupted: !writing && chapter.status === "partial",
    process: writing ? toProcess({ thought: job.detail.thought || "", rounds: [] }, DOING[job.step] || "thinking") : toProcess(material.work, null, chapter.status === "partial"),
    needs: material.needs,
    withheld: material.withheld,
    techniques: material.techniques.map((name) => ({ name, how: "" })),
    materials: material.materials,
  };
}

export const stepBody = (field, value) => {
  if (field === "result") return { done: value.ok, result: value.text, situation: value.extra, situation_good: value.tone ? value.tone === "good" : null };
  return { [{ resultText: "result", extraText: "situation" }[field] || field]: value };
};

// ---- 一卷 ----

export const toVolume = (volume, toLine, nameOf) => ({
  ...volume,
  label: nameOf(volume.id),
  lines: volume.lines.map(toLine),
  cards: volume.cards.map((c) => {
    const chapters = c.chapter_list.map(toChapter);
    return { ...c, label: nameOf(c.id), steps: c.steps.map((s) => toStep(s, { chapters })) };
  }),
});
