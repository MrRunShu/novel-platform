// 线库里一条故事线的排布：纯函数，不碰页面元素，node 能直接测。坐标单位是设计像素（整页缩放之前的）。
// 先后按 step.order，不按章号：推好还没分章的步也有位置，但和前后都不算间隔。「多久没出现」只数写完的章。
//
// step：{ id, order, card_id, chapters: [起, 止] | null, result: { ok, tone, … } | null }
// progress：{ last, ranges: [[起, 止], …] }，last 是写完的最后一章，ranges 是写完的章，按先后、不重叠。

import { nextLevel } from "../route/layout.js";

export const MAP = { height: 384, stepGap: 196, firstX: 104, tail: 132, top: 136, bottom: 260, maxUnit: 34 };
export const MINI = { width: 230, height: 44 };
const DOTS_WIDTH = [0, 48, 104]; // 两步之间那串小点占的宽：不画、短、长
const MINI_ALL_DOTS = 14; // 步数超过这么多，小起伏只画最后一个点
const HOT = 3;
const COLD = 25;

const fixed = (v) => v.toFixed(1);

// [from, to] 里写完了几章、写完的最后一章是第几章
export function writtenIn(ranges, from, to) {
  let done = 0;
  let last = 0;
  for (const [a, b] of ranges) {
    const lo = Math.max(a, from);
    const hi = Math.min(b, to);
    if (hi < lo) continue;
    done += hi - lo + 1;
    last = Math.max(last, hi);
  }
  return { done, last };
}

export const isWritten = (progress, no) => writtenIn(progress.ranges, no, no).done === 1;

// 一条线的家底。返回：
// steps（排好先后）、levels（每一步之前和最后的高低，比步多一个）、low／high、
// parts[i] = { state: "none"｜"part"｜"done", last 写到第几章, unplanned 没分章 }、seen 最近写到的章（0 = 没写过）、
// idle 之后又写完了几章、tier：fin 已完结｜none 没有步｜new 排了没写｜hot 3 章以内｜mid｜cold 25 章以上
export function lineStat(input, { closed = false, progress }) {
  const steps = [...input].sort((a, b) => a.order - b.order);
  const levels = [0];
  for (const s of steps) levels.push(s.result ? nextLevel(levels.at(-1), s.result) : levels.at(-1));
  const parts = steps.map((s) => {
    if (!s.chapters) return { state: "none", last: 0, unplanned: true };
    const [from, to] = s.chapters;
    const { done, last } = writtenIn(progress.ranges, from, to);
    return { state: !done ? "none" : done === to - from + 1 ? "done" : "part", last, unplanned: false };
  });
  const seen = Math.max(0, ...parts.map((p) => p.last));
  const idle = seen ? writtenIn(progress.ranges, seen + 1, Math.max(progress.last, seen)).done : 0;
  const tier = closed ? "fin" : !steps.length ? "none" : !seen ? "new" : idle <= HOT ? "hot" : idle < COLD ? "mid" : "cold";
  return { steps, levels, low: Math.min(...levels), high: Math.max(...levels), parts, seen, idle, tier };
}

// 两步之间隔几章 → 小点分三档：0～2 不画，3～15 短，16 以上长
export const gapTier = (chapters) => (chapters <= 2 ? 0 : chapters <= 15 ? 1 : 2);
const tailTier = { mid: 1, cold: 2 };

const chaptersBetween = (a, b) => (a.chapters && b.chapters ? Math.max(0, b.chapters[0] - a.chapters[1] - 1) : 0);

const curve = (x0, y0, x1, y1) => {
  const h = (x1 - x0) / 2;
  return `C${fixed(x0 + h)} ${fixed(y0)} ${fixed(x1 - h)} ${fixed(y1)} ${fixed(x1)} ${fixed(y1)}`;
};

// 大图。relationCount(step) 是这一步有几条和别的线的关系：有就把步上的字再抬 14，让出关系的短线。返回：
// width 总宽、nodes 圆点和字的位置、roads 一段段路、dots 小点串、zones 故事卡分区、end 末尾在哪
export function layoutLine(stat, { closed = false, relationCount = () => 0 } = {}) {
  const { steps, levels, parts } = stat;
  const n = steps.length;
  const unit = Math.min(MAP.maxUnit, (MAP.bottom - MAP.top) / (stat.high - stat.low || 1));
  const y = (level) => (MAP.top + MAP.bottom) / 2 - (level - (stat.high + stat.low) / 2) * unit;

  const xs = [];
  const gaps = [];
  let x = MAP.firstX;
  steps.forEach((s, i) => {
    xs.push(x);
    const chapters = i < n - 1 ? chaptersBetween(s, steps[i + 1]) : 0;
    gaps.push({ chapters, width: DOTS_WIDTH[gapTier(chapters)] });
    x += MAP.stepGap + gaps[i].width;
  });
  const end = { x: n ? xs[n - 1] + MAP.tail : MAP.firstX, y: y(levels[n]), dots: closed || !n ? 0 : DOTS_WIDTH[tailTier[stat.tier] || 0] };
  const width = end.x + end.dots + 150;

  const nodes = [];
  const roads = [];
  const dots = [];
  const zones = [];
  steps.forEach((s, i) => {
    const y0 = y(levels[i]);
    const y1 = y(levels[i + 1]);
    const to = i < n - 1 ? xs[i] + MAP.stepGap : end.x;
    roads.push({ id: s.id, from: xs[i], to, d: `M${xs[i]} ${fixed(y0)}` + curve(xs[i], y0, to, y1), planned: parts[i].state !== "done" });
    if (gaps[i].width) dots.push({ x: to + 8, y: y1, width: gaps[i].width - 22, labelX: to + gaps[i].width / 2 - 3, chapters: gaps[i].chapters });
    // 前一段从上面下来时，步上的字会压到线，抬高落差的四成
    const fall = i > 0 && !gaps[i - 1].width ? Math.max(0, y0 - y(levels[i - 1])) * 0.4 : 0;
    const lift = 18 + fall + (relationCount(s) ? 14 : 0);
    nodes.push({ step: s, index: i, x: xs[i], y: y0, part: parts[i], labelBottom: MAP.height - y0 + lift, below: Math.max(y0, y1) + 14 });
    if (s.card_id !== zones.at(-1)?.cardId) zones.push({ cardId: s.card_id, x: i ? xs[i] - 64 : 0 });
  });
  if (end.dots) dots.push({ x: end.x + 8, y: end.y, width: end.dots - 14, chapters: 0 });
  // 最后一格一直铺到窗口右边，图比窗口窄时不露底
  zones.forEach((z, i) => (z.width = (i < zones.length - 1 ? zones[i + 1].x : width + 2400) - z.x));
  return { width, nodes, roads, dots, zones, end };
}

// 分区的名字跟着横移，一直留在看得见的地方
export const zonePad = (zone, map, offset) => Math.max(0, Math.min(Math.min(zone.width, map.width - zone.x) - 150, offset - zone.x));

// 和别的线的关系，画在圆点上的一小截。hit 交汇是一道斜杠；join 并入、spawn 引出往外走，incoming 是别的线指过来的
export function relationStub({ x, y }, { kind, incoming }, index) {
  const lift = index * 6;
  if (kind === "hit") return `M${x - 17} ${fixed(y + 15)}L${x + 17} ${fixed(y - 15)}`;
  return incoming
    ? `M${x - 34} ${fixed(y - 23 - lift)}Q${x - 10} ${fixed(y - 20 - lift)} ${x} ${fixed(y)}`
    : `M${x} ${fixed(y)}Q${x + 10} ${fixed(y - 20 - lift)} ${x + 34} ${fixed(y - 23 - lift)}`;
}

export const maxOffset = (map, view) => Math.max(0, map.width - view);
export const clampOffset = (map, view, offset) => Math.min(maxOffset(map, view), Math.max(0, offset));
export const centerOffset = (map, view, index) => clampOffset(map, view, map.nodes[index].x - view / 2 + 70);
export const pageStep = (view) => Math.max(MAP.stepGap, view - MAP.stepGap);

// 整条线的小图：放不下时才有。viewBox 0 0 1000 40，横竖各自拉伸；left／width 是百分比，top 是像素
export function layoutOverview(map) {
  const px = (x) => (x / map.width) * 1000;
  const py = (y) => 6 + ((y - MAP.top) / (MAP.bottom - MAP.top)) * 28;
  const pct = (x) => (x / map.width) * 100;
  const { nodes, roads } = map;
  let d = "";
  nodes.forEach((node, i) => {
    const next = nodes[i + 1]?.y ?? map.end.y;
    d += `${i ? "L" : "M"}${fixed(px(node.x))} ${fixed(py(node.y))}` + curve(px(node.x), py(node.y), px(roads[i].to), py(next));
  });
  const middle = (a, b) => (nodes[a].x + nodes[b].x) / 2;
  return {
    d,
    marks: nodes.map((node, i) => {
      const from = i ? middle(i - 1, i) : 0;
      const to = i < nodes.length - 1 ? middle(i, i + 1) : map.width;
      return { index: i, left: pct(node.x), top: 3 + py(node.y), hollow: node.part.state === "none", hitLeft: pct(from), hitWidth: pct(to - from) };
    }),
  };
}

// 列表里每行的小起伏，右边缘的细线＝现在：曲线离它越远，越久没写到。没有步返回 null
export function layoutMini(stat, { closed = false } = {}) {
  const { levels, parts } = stat;
  const n = parts.length;
  if (!n) return null;
  const right = MINI.width - 1;
  const tail = closed ? 0 : { mid: 26, cold: 66 }[stat.tier] || 0;
  const endX = closed ? 168 : right - (tail || 6);
  const gap = Math.min(30, 150 / n);
  const x = (i) => endX - (n - i) * gap;
  const y = (level) => (stat.high === stat.low ? 22 : 37 - ((level - stat.low) / (stat.high - stat.low)) * 30);
  let d = `M${fixed(x(0))} ${fixed(y(levels[0]))}`;
  for (let i = 0; i < n; i++) d += curve(x(i), y(levels[i]), x(i + 1), y(levels[i + 1]));
  const dots = parts.map((p, i) => ({ x: x(i), y: y(levels[i]), last: i === n - 1, hollow: p.state === "none" })).filter((p) => n <= MINI_ALL_DOTS || p.last);
  const endY = y(levels[n]);
  return { d, dots, tail: tail ? { x: endX + 4, y: endY, width: right - endX - 7 } : null, end: closed ? { x: endX, y: endY } : null };
}
