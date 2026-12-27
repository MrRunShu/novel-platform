// 后端的叫法换成页面的叫法：书架、侧栏的树、总览、故事线。故事卡页的在 cardShapes.js。全是纯函数。
import { LINE_COLORS } from "../ui/linePalette.js";
import { COMMON } from "../labels/base.js";
import { countInbox, ownInbox } from "./inbox.js";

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
  return { type: "volume", id: v.id, name: v.name, premise: "", state: volumeState(children), chapters, planned_chapters: chapters, children };
}

// 没起名的按它在全书排第几叫，页面上到处都用这一个叫法（label）；name 还是空的，改名时才知道没起过
export function toTree(entries) {
  let cards = 0;
  let volumes = 0;
  const called = (node) => {
    const nth = node.type === "volume" ? COMMON.nthVolume(++volumes) : COMMON.nthCard(++cards);
    return { ...node, label: node.name || nth, children: node.children.map(called) };
  };
  return entries.map((x) => called(x.kind === "volume" ? toVolumeNode(x) : toCardNode(x)));
}

export const cardNodes = (tree) => tree.flatMap((n) => (n.type === "volume" ? n.children : [n]));

// 每一项上：AI 是不是正在干活、有几件待处理
export function withWork(tree, jobOf, inbox) {
  const mark = (node) => ({ ...node, running: jobOf(node.id)?.state === "running", waiting: countInbox(ownInbox(inbox, node)), children: node.children.map(mark) });
  return tree.map(mark);
}

// ---- 故事线 ----

const colorOf = (l) => l.color || LINE_COLORS[(l.serial - 1) % LINE_COLORS.length].color;
const toSeed = (s) => ({ id: s.id, plantStepId: s.plant_step_id, plantText: s.what, closeStepId: s.close_step_id, closeText: s.closed_text });
// 路线图、换线小窗、线卡上用的一条线
export const toLine = (l) => ({ id: l.id, name: l.name, intro: l.intro, color: colorOf(l), seeds: l.seeds.map(toSeed) });
// 线库整页，都是 LinesPage 的同名输入
export const toLinesPage = ({ lines, pending, candidates, seeds, cards, progress }, nameOf) => ({
  lines: lines.map((l) => ({ ...l, color: colorOf(l) })),
  pending: [...pending, ...candidates],
  seeds,
  cards: cards.map((c) => ({ ...c, name: nameOf(c.id) })),
  progress,
});

// ---- 总览 ----

const TASKS = { chat: "chat", world: "world", plot: "push", review: "audit", writing: "write", after_chapter: "after" };

// 总览的大字只摆得下两行：卡名太长就截短，后面「第几章写什么」才看得见
const NAME_MOST = 12;
const shortNames = (text) => text.replace(/「([^」]+)」/g, (all, name) => (Array.from(name).length > NAME_MOST ? `「${Array.from(name).slice(0, NAME_MOST - 1).join("")}…」` : all));

export function toOverview({ title, next, world, usage, words, lines }, tree, inbox) {
  const cards = cardNodes(tree);
  const mark = (n) => ({ ...n, is_current: n.type === "card" && next.target === `card:${n.id}`, children: n.children.map(mark) });
  return {
    title,
    words,
    world,
    tree: tree.map(mark),
    written_chapters: cards.reduce((n, c) => n + c.chapters, 0),
    waiting: countInbox(inbox),
    next: { title: shortNames(next.text), full: next.text, button: next.label || COMMON.see, sub: "", at: null, target: next.target || "new:card" },
    lines: { count: lines.count, open: lines.open, recent: lines.recent.map((l) => ({ ...l, color: colorOf(l) })) },
    usage: { ...usage, by_task: Object.fromEntries(Object.entries(usage.by_task).map(([task, n]) => [TASKS[task], n])) },
  };
}
