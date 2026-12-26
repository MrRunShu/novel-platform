// 一张故事卡：后端给的几份（卡、路线图、推演、分章方案、正在干的活）→ 故事卡页要的样子（形状见 cardpage/CardPage.js）。全是纯函数。
import { refType } from "../ui/refs.js";

const isDone = (c) => c.status === "done";
const STATUS = { planned: "none", partial: "half", done: "done" };
const RUNS = ["running", "waiting"];

// ---- AI 正在干的活 ----

// 后端说的步子 → labels/base.js 的 PHASES；没列的后半句不写
const PHASE = {
  push: { event: "event", result: "result", review: "review", checking: "checking" },
  write: { prepare: "thinking", writing: "writing", compressing: "revising", after: "checking" },
};

export function toRun(job, chapters) {
  if (!job || !RUNS.includes(job.state)) return null;
  const { detail, kind, id, state, step } = job;
  const run = { id, kind, state, phase: PHASE[kind]?.[step] || "", stopping: false };
  if (kind !== "write") return { ...run, n: detail.n || 1, of: detail.of };
  const many = detail.items?.length > 1 || detail.rest;
  return { ...run, kind: many ? "write_many" : detail.mode === "rewrite" ? "rewrite" : "write", n: chapters.find((c) => c.id === detail.chapter_id)?.no || detail.position, of: detail.total };
}

// ---- 路线图 ----

const headOf = (ref) => (refType(ref) === "person" ? "人物" : "设定");
const toCapsule = ({ ref, name }) => ({ ref, name, head: headOf(ref) });

function toResult({ done, result, situation, situation_good: good }) {
  if (done === null) return null;
  return { ok: done, text: result, tone: situation ? (good ? "good" : "bad") : null, extra: situation };
}

function toStep(s, { affected, chapters, run }) {
  const own = chapters.filter((c) => c.stepIds.includes(s.id));
  const pushing = run?.kind === "push" && run.state === "running";
  return {
    id: s.id,
    stageId: s.stage_id,
    event: s.event,
    eventShort: s.event_short,
    choice: s.choice,
    options: s.options.map((o) => o.text),
    result: toResult(s),
    lineId: s.line_id || "",
    extraLineIds: [],
    written: chapters.length ? own.length > 0 && own.every(isDone) : null,
    pending: s.options.length > 0 && !s.choice,
    thinking: pushing && s.n === run.n,
    mark: affected[s.id] ? "affected" : "",
    why: affected[s.id] || [],
    outOfDate: own.some((c) => c.outOfDate && c.status !== "none"),
    refs: s.new.map(toCapsule),
  };
}

const toStage = (g) => ({
  id: g.id,
  name: g.name,
  intro: g.intro,
  premise: g.premise,
  leadIn: g.lead_in,
  estChapters: g.est_chapters,
  rewritten: [],
  needsCheck: false,
});

const toChapter = (c, i) => ({ id: c.id, no: c.no || i + 1, title: c.title, story: c.story, status: STATUS[c.status], stepIds: c.step_ids, outOfDate: c.out_of_date });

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
  const steps = route.steps.map((s) => toStep(s, { affected: route.affected, chapters, run }));
  const at = nodes.findIndex((n) => n.id === card.id);
  const used = new Map(route.steps.flatMap((s) => [...s.uses, ...s.new]).filter((x) => ["entry", "person"].includes(refType(x.ref))).map((x) => [x.ref, x]));
  return {
    run,
    steps,
    chapters,
    stages: route.stages.map(toStage),
    cards: nodes.map((n) => ({ id: n.id, name: n.name, phase: n.id === card.id ? phaseOf({ run, steps, chapters }) : listPhase(n) })),
    card: {
      id: card.id,
      name: card.title,
      bookName,
      premise: card.core,
      settings: [...used.values()].map(toCapsule),
      prevId: nodes[at - 1]?.id || "",
      nextId: nodes[at + 1]?.id || "",
      canPromote: false,
      phase: phaseOf({ run, steps, chapters, waiting: route.issues.some((x) => !x.weak) }),
      origin: push.aims.opening,
    },
  };
}

// ---- 看一章 ----

// 正在写的这一章，正文用事件流里逐字来的那份；写之前、写之后用库里的
export function toChapterDetail(chapter, material, job, live) {
  const writing = job?.kind === "write" && job.state === "running" && job.detail.chapter_id === chapter.id;
  const streaming = writing && live?.chapter_id === chapter.id;
  return {
    chapterId: chapter.id,
    text: streaming ? live.text : chapter.body,
    interrupted: !writing && chapter.status === "partial",
    process: writing ? { phase: PHASE.write[job.step] || "thinking", interrupted: false, thought: [], wrote: "", found: [], changed: [] } : null,
    needs: material.needs,
    withheld: material.withheld,
    techniques: material.techniques.map((name) => ({ name, how: "" })),
    materials: material.materials,
  };
}

// 段落怎么分和 cardpage/model.js 的 paragraphs 一样：空行、换行都算
export function replaceParagraph(body, index, before, value) {
  const parts = [...body.matchAll(/[^\n]+/g)].filter((m) => m[0].trim());
  const hit = parts[index];
  if (!hit || hit[0].trim() !== before) throw new Error("这一段刚才在别处改过，请先看看现在的正文。你打的字还在。");
  return body.slice(0, hit.index) + value + body.slice(hit.index + hit[0].length);
}

export const stepBody = (field, value) => {
  if (field === "result") return { done: value.ok, result: value.text, situation: value.extra, situation_good: value.tone ? value.tone === "good" : null };
  return { [{ resultText: "result", extraText: "situation" }[field] || field]: value };
};
