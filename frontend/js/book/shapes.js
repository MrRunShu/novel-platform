// 后端的叫法换成页面的叫法：书架、侧栏的树、总览、故事线。故事卡页的在 cardShapes.js。全是纯函数。
import { LINE_COLORS } from "../ui/linePalette.js";
import { refOf } from "../ui/refs.js";

// ---- 书架 ----

export const toBook = (b) => ({
  id: b.novel_id,
  name: b.title,
  created: b.created_at,
  last_opened: b.last_opened || null,
  chapters: b.progress?.chapters || 0,
  where: b.where || null,
  broken: b.problem ? { reason: b.problem } : null,
});

// ---- 侧栏的树 ----

const STATE = { not_started: "none", working: "half", done: "done" };

const toCardNode = (c) => ({
  type: "card",
  id: c.id,
  name: c.title,
  premise: c.preview,
  state: STATE[c.progress],
  waiting: c.waiting,
  chapters: c.chapters,
  planned_chapters: c.chapters + c.partial_chapters + c.planned_chapters,
  children: [],
});

function volumeState(cards) {
  if (cards.length && cards.every((c) => c.state === "done")) return "done";
  return cards.some((c) => c.state !== "none") ? "half" : "none";
}

function toVolumeNode(v) {
  const children = v.cards.map(toCardNode);
  const chapters = children.reduce((n, c) => n + c.chapters, 0);
  return { type: "volume", id: v.id, name: v.name, premise: "", state: volumeState(children), waiting: 0, chapters, planned_chapters: chapters, children };
}

export const toTree = (entries) => entries.map((x) => (x.kind === "volume" ? toVolumeNode(x) : toCardNode(x)));

export const cardNodes = (tree) => tree.flatMap((n) => (n.type === "volume" ? n.children : [n]));

// 停下来等作者的、出错的活也算一件待处理
const ASKS = ["waiting", "failed", "interrupted"];
export function withJobs(tree, jobOf) {
  const mark = (node) => {
    const job = jobOf(node.id);
    return { ...node, running: job?.state === "running", waiting: node.waiting + (ASKS.includes(job?.state) ? 1 : 0), children: node.children.map(mark) };
  };
  return tree.map(mark);
}

// ---- 故事线 ----

export const toLine = (l) => ({
  id: l.id,
  name: l.name,
  intro: l.role,
  color: LINE_COLORS[(l.serial - 1) % LINE_COLORS.length].color,
  open: l.open,
  chapter_no: l.last_place?.chapter_no || 0,
  serial: l.serial,
  seeds: [],
});

// ---- 总览 ----

// 后端说的去处（#/n/书/… 这种地址，或一个引用）→ 引用
function targetOf(target) {
  const [page, id] = target.startsWith("#/") ? target.split("?")[0].split("/").slice(3) : ["ref"];
  if (page === "ref") return target;
  if (page === "node") return "page:world";
  return id === "new" ? "new:card" : refOf(page, id);
}

const TASKS = { chat: "chat", world: "world", plot: "push", review: "audit", writing: "write", after_chapter: "after" };
const RECENT = 3;

export function toOverview({ title, next, world, usage, words }, tree, lines) {
  const cards = cardNodes(tree);
  const open = lines.filter((l) => l.open);
  return {
    title,
    words,
    world,
    tree,
    written_chapters: cards.reduce((n, c) => n + c.chapters, 0),
    waiting: cards.reduce((n, c) => n + c.waiting, 0),
    next: { title: next.text, button: next.primary.label, sub: next.note, at: null, target: targetOf(next.primary.target) },
    lines: { count: lines.length, open: open.length, recent: [...open].sort((a, b) => b.chapter_no - a.chapter_no || b.serial - a.serial).slice(0, RECENT) },
    usage: { ...usage, by_task: Object.fromEntries(Object.entries(usage.by_task).map(([task, n]) => [TASKS[task], n])) },
  };
}
