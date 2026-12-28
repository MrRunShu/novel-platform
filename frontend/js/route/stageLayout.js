// 剧情路线图（故事卡页）的排布：给一份故事（stageStory.js 的 storyOf）和框有多大，算出每样东西画在哪。纯函数，不碰页面。
// 平时一截只占一小段宽；撑开的那一截按每章上下的字有多宽排开。撑开、合上的动画就是两种宽度之间按 t 取中间值，再算一遍。
import { STAGE_ROUTE } from "../labels/stageRoute.js";
import { OTHERS_VIEW, cut } from "./stageStory.js";
import { textWidth } from "./textWidth.js";
import { layoutTips } from "./tipLayout.js";

export const ALL = "*"; // 每一截都撑开
const AND = "|";
// 撑开的是哪几截，写成一个词：一截就是它的 key，几截连着写，ALL 是全部，空是都合着
export const opening = (keys) => keys.join(AND) || null;
export const shutting = (open, key) => opening(open.split(AND).filter((x) => x !== key)); // 只合上这一截
export const opens = (open, key) => open === ALL || (!!open && open.split(AND).includes(key));

const GEO = { x0: 150, top: 104, rise: 22, gap: 66, edge: 76, tail: 70 };
const ASIDE_H = 38;
const LABEL = { title: 7, aside: 9, view: 5, next: 8 }; // 图上的字最多几个
const SIZE = { label: 12.5, small: 11.5 };

const clamp = (x, low, high) => Math.max(low, Math.min(high, x));
const sum = (list, of) => list.reduce((n, x) => n + of(x), 0);

/**
 * 一张阶段卡在转折点后面断开，断成几截；没有转折点就是一截。点开、合上都以一截为单位。
 * → [{ key, stageId, chapters, turn 收在这一截末尾的转折点, pending 还没定的那一章在这一截里, lastOfStage }]
 */
export function segmentsOf(story) {
  const all = [];
  for (const stage of story.stages) {
    let seg = { stageId: stage.id, chapters: [], turn: null, pending: false };
    all.push(seg);
    for (const chapter of story.chapters.filter((c) => c.stageId === stage.id)) {
      seg.chapters.push(chapter);
      if (!chapter.turning) continue;
      seg.turn = chapter;
      seg = { stageId: stage.id, chapters: [], turn: null, pending: false };
      all.push(seg);
    }
  }
  const segs = all.filter((g, i) => g.chapters.length || i === all.length - 1);
  const last = segs[segs.length - 1];
  if (last && story.next) last.pending = true;
  else if (last && !last.chapters.length && segs.length > 1 && segs[segs.length - 2].stageId === last.stageId) segs.pop();
  const count = {};
  return segs.map((g, i) => {
    count[g.stageId] = (count[g.stageId] || 0) + 1;
    return { ...g, index: i, key: `${g.stageId}:${count[g.stageId]}`, lastOfStage: segs[i + 1]?.stageId !== g.stageId };
  });
}

export const segmentOf = (segs, chapterId) => segs.find((g) => g.chapters.some((c) => c.id === chapterId))?.key || null;

// 一条插曲写在图上的两行字，和它占的半宽。view 是谁的视角
export function asideText(aside) {
  const words = (aside.kinds.length ? aside.kinds : [STAGE_ROUTE.aside]).map((kind) => (kind === OTHERS_VIEW && aside.viewpoint ? STAGE_ROUTE.view(cut(aside.viewpoint, LABEL.view)) : kind));
  const plants = aside.plants.length > 0;
  const text = cut(aside.text, LABEL.aside);
  const head = textWidth(words.join("") + (plants ? STAGE_ROUTE.plants : ""), SIZE.small) + words.length * 15;
  return { words, plants, text, half: Math.max(textWidth(text, SIZE.label), head, 52) / 2 + 8 };
}

const titleOf = (chapter) => cut(chapter.title, LABEL.title);

// 一章上下的字往左右各占多宽
function halfWidth(chapter) {
  let half = 24;
  for (const q of chapter.asides) half = Math.max(half, Math.max(textWidth(cut(q.text, LABEL.aside), SIZE.label), 52) / 2 + 8);
  if (chapter.turning) return Math.max(half, 52);
  return chapter.rise ? Math.max(half, textWidth(titleOf(chapter), SIZE.label) / 2 + 5) : half;
}

// 每一截合着多宽（shut）、撑开多宽（full），撑开时每一章离这一截开头多远
function measure(segs, width) {
  const avail = Math.max(360, width - GEO.x0 - GEO.edge);
  const minAll = segs.length * GEO.edge;
  const out = segs.map((g) => {
    const slots = g.chapters.length + (g.pending ? 1 : 0) + (g.turn ? 0 : g.lastOfStage ? 0.75 : 0.35);
    const room = width - 94 - (minAll - GEO.edge);
    const each = clamp((room - 30) / Math.max(1, slots), GEO.gap, 100);
    const halves = g.chapters.map(halfWidth);
    const lastHalf = halves.length ? halves[halves.length - 1] : 24;
    let at = 0;
    const offsets = halves.map((h, i) => (at += Math.max(GEO.gap, h + (i ? halves[i - 1] : 0) + 10)));
    if (g.pending) at += Math.max(GEO.gap, lastHalf + 36);
    const trailing = slots - g.chapters.length - (g.pending ? 1 : 0) > 0.5 ? 56 : 26;
    const spread = at + Math.max(trailing, g.pending ? 40 : lastHalf + 10);
    return { ...g, slots, offsets, pendingAt: at, spread, full: Math.max(Math.min(380, room), slots * each + 30, spread) };
  });
  shrink(out, avail);
  return { segs: out, avail };
}

// 合着时按章数分宽：章多的宽一点，但不按比例，再短的也留够最小宽
function shrink(segs, avail) {
  const least = clamp(avail / Math.max(1, segs.length), 56, 84);
  const weight = (g) => Math.pow(g.slots, 0.6);
  const total = sum(segs, weight) || 1;
  for (const g of segs) g.shut = Math.min(g.full, Math.max(least, (avail * weight(g)) / total));
  for (let i = 0; i < 9; i++) {
    const over = sum(segs, (g) => g.shut) - avail;
    const fat = segs.filter((g) => g.shut > least + 0.5);
    const spare = sum(fat, (g) => g.shut - least);
    if (over <= 1 || !spare) return;
    for (const g of fat) g.shut -= Math.min(g.shut - least, (over * (g.shut - least)) / spare);
  }
}

// 撑开某一截时，各截占多宽；shift 是整张图往左让出起点那一块多少
function widthsFor(segs, avail, open) {
  const chosen = segs.filter((g) => opens(open, g.key));
  const shift = chosen.length && chosen[0] !== segs[0] ? 120 : 0;
  if (!chosen.length) return { widths: segs.map((g) => g.shut), shift: 0 };
  const rest = sum(segs, (g) => (chosen.includes(g) ? 0 : g.shut)) || 1;
  const squeeze = clamp((avail + shift - sum(chosen, (g) => g.full)) / rest, 0, 1);
  return { widths: segs.map((g) => (chosen.includes(g) ? g.full : Math.max(Math.min(g.shut, GEO.edge), g.shut * squeeze))), shift };
}

// 最后一章就是转折点的阶段：菱形和终点挨在一起，两边的字会叠。菱形后面留出这么多给终点
const turnsAtEnd = (g) => !!g.turn && g.lastOfStage;
const roomForEnd = (g, width) => (turnsAtEnd(g) ? Math.min(120, width * 0.4) : 0);

// 给定每截的宽，算每一章在哪
function place(segs, widths, shift) {
  const at = {};
  let x = GEO.x0 - shift;
  const spans = segs.map((g, k) => {
    const from = x;
    const width = widths[k];
    const b = g.full > g.shut + 1 ? clamp((width - g.shut) / (g.full - g.shut), 0, 1) : 1;
    const spot = (even, real) => from + (width - roomForEnd(g, width)) * (even / g.slots) * (1 - b) + width * (real / g.spread) * b;
    g.chapters.forEach((c, i) => (at[c.id] = spot(i + 1, g.offsets[i])));
    if (g.pending) at.next = spot(g.chapters.length + 1, g.pendingAt);
    x += width;
    return { from, to: x, width };
  });
  return { at, spans, width: x + GEO.tail };
}

// 图比框宽时，先停在哪：点着的那一章居中；正审着的从 lead 那一章看起；撑开的一截放得下就居中，放不下就停在正在写的地方
function restingAt(segs, placed, open, width, { focus, lead }) {
  if (placed.width <= width) return 0;
  const k = open === ALL ? -1 : segs.findIndex((g) => opens(open, g.key));
  const least = width - placed.width;
  let want = least;
  if (focus && placed.at[focus] != null) want = width / 2 - placed.at[focus];
  else if (lead && placed.at[lead] != null) want = width * LEAD_FROM - placed.at[lead];
  else if (k >= 0) {
    const { from, to } = placed.spans[k];
    const live = segs[k].pending || segs[k].chapters.some((c) => c.state === "writing");
    if (to - from <= width - 120) want = width / 2 - (from + to) / 2;
    else want = live ? width - 110 - to : 60 - from;
  }
  return clamp(want, least, 0);
}

// 正审着的那一章该在框里这一段（占框宽的几成）；出去了才挪图
const LEAD_FROM = 0.2;
const LEAD_TO = 0.72;
export function panToSee(x, width) {
  if (x < width * LEAD_FROM) return width * LEAD_FROM - x;
  return x > width * LEAD_TO ? width * LEAD_TO - x : 0;
}

const f1 = (n) => n.toFixed(1);
const curve = (a, b) => {
  const mid = (a.x + b.x) / 2;
  return ` C${f1(mid)},${f1(a.y)} ${f1(mid)},${f1(b.y)} ${f1(b.x)},${f1(b.y)}`;
};
export const roadPath = (a, b) => `M${f1(a.x)},${f1(a.y)}${curve(a, b)}`;

/**
 * 算出一帧。
 * view：{ width, height 框多大, open 撑开哪几截（见 opening；null 是都合着）, prev 上一次撑开的, t 动画走到哪（0–1）, from 动画开始时图挪到了哪, pan 作者又挪了多少, focus 点着的那一章, lead 撑开时从哪一章看起, tips 提议改图的几条，见 tipLayout.js }
 * → { segs, width, shift, x 图往左挪了多少（≤0）, pan 收进边界以后的, over 图比框宽, moving, start, zones, meta, goals, roads, hills, dots, turns, titles, asides, more, next, suggestion, ends, tips }
 *   每样带 x、y 和 fade（0 看不见–1 看得见）。
 */
export function layoutStageRoute(story, view) {
  const { width, height, open = null, prev = open, t = 1, from = 0, pan = 0, focus = "", lead = "", tips = [] } = view;
  const { segs, avail } = measure(segmentsOf(story), width);
  const levels = [0, ...story.chapters.map((c) => c.level)];
  const top = Math.max(...levels);
  const base = height - (height < 300 ? 92 : 122);
  const range = Math.max(20, base - GEO.top);
  const rise = Math.min(GEO.rise, range / Math.max(1, top));
  const floor = base - (range - rise * top) * 0.3;
  const yOf = (level) => floor - level * rise;

  const ease = 1 - Math.pow(1 - t, 4);
  const mix = (a, b) => a + (b - a) * ease;
  const was = widthsFor(segs, avail, prev);
  const will = widthsFor(segs, avail, open);
  const shift = mix(was.shift, will.shift);
  const placed = place(segs, will.widths.map((w, i) => mix(was.widths[i], w)), shift);
  const settled = place(segs, will.widths, will.shift);
  const rest = restingAt(segs, settled, open, width, { focus, lead });
  const x = t < 1 ? mix(from, rest) : clamp(rest + pan, Math.min(0, width - settled.width), 0);
  const isOpen = (g, which) => opens(which, g.key);
  segs.forEach((g, k) => {
    Object.assign(g, placed.spans[k]);
    g.open = isOpen(g, open);
    g.u = mix(isOpen(g, prev) ? 1 : 0, g.open ? 1 : 0); // 撑开了多少
    g.seen = Math.min(g.to, width - x) - Math.max(g.from, -x); // 露在框里的有多宽
    g.show = clamp((g.u - 0.45) / 0.55, 0, 1); // 一章一章的字，撑开一半以后才显
  });

  const frame = {
    segs, shift, x, width: placed.width,
    pan: t < 1 ? pan : x - rest,
    over: settled.width > width + 1,
    moving: t < 1,
    canRight: x > width - settled.width + 1,
    left: -x, right: -x + width,
    anyOpen: Math.max(0, ...segs.map((g) => g.u)),
    start: { x: GEO.x0 - shift, y: yOf(0), fade: 1 - shift / 120 },
  };
  const spot = (c) => ({ x: placed.at[c.id], y: yOf(c.level) });
  const endY = yOf(story.chapters.length ? story.chapters[story.chapters.length - 1].level : 0);
  const points = [{ ...frame.start }];
  for (const g of segs) {
    for (const c of g.chapters) points.push({ ...spot(c), chapter: c, seg: g });
    if (g.pending) points.push({ x: placed.at.next, y: endY, chapter: null, seg: g });
  }

  const marks = chapterMarks(frame, spot, height);
  const coming = ahead(story, frame, points, endY, marks.turns);
  const spots = Object.fromEntries(segs.flatMap((g) => g.chapters.map((c) => [c.id, spot(c)])));
  return {
    ...frame,
    spots,
    ...stageBands(story, frame, view),
    roads: points.slice(1).map((p, i) => ({ d: roadPath(points[i], p), done: p.chapter?.state === "done", lineId: p.chapter?.state === "done" ? p.chapter.lineId : "" })),
    hills: segs.map((g) => hillOf(g, points, height)).filter(Boolean),
    ...marks,
    ...coming,
    tips: layoutTips(tips, { story, frame: { ...frame, ...marks, ...coming }, points, spotOf: (id) => spots[id], height }),
  };
}

export const LEAST_SEEN = 130; // 一截只露出一条边时，「阶段目标」「合上」不写，写了也是半截
// 顶上阶段名那一条、合着时底下的「第几章到第几章」、撑开时的「阶段目标」
function stageBands(story, { segs, x, width, left }, view) {
  const zones = [];
  story.stages.forEach((stage, i) => {
    const own = segs.filter((g) => g.stageId === stage.id);
    if (!own.length) return;
    const from = i ? own[0].from : Math.min(0, left);
    const to = i === story.stages.length - 1 ? Math.max(width, view.width - x) + 400 : own[own.length - 1].to;
    const chapters = own.flatMap((g) => g.chapters);
    const seen = Math.min(to, left + view.width) - Math.max(from, left);
    zones.push({
      stage, x: from, width: to - from, alt: i % 2 === 1,
      indent: Math.max(10, Math.min(to - from - 150, left - from + (x < -1 ? 46 : 10))),
      range: chapters.length && own[0].width > 170 ? [chapters[0].no, chapters[chapters.length - 1].no] : null,
      brief: seen < (own[0].width > 170 ? 250 : 170), // 「审过」两个字放不下，只留一个勾
    });
  });
  const goals = segs
    .filter((g) => g.u > 0.01 && g.seen > LEAST_SEEN && !(g.open && segs.some((q) => q.open && q.stageId === g.stageId && q.index < g.index)))
    .map((g) => {
      const gx = Math.max(g.from + 14, Math.min(g.to - 220, left + (x < -1 ? 46 : 14)));
      return { key: g.key, stage: story.stages.find((s) => s.id === g.stageId), x: gx, width: Math.max(0, Math.min(g.to - 14, left + view.width - 76) - gx), fade: g.show };
    });
  const meta = segs.filter((g) => g.width > 80 && g.u < 0.99).map((g) => ({ key: g.key, x: g.from, width: g.width, pending: g.pending, range: g.chapters.length ? [g.chapters[0].no, g.chapters[g.chapters.length - 1].no] : null, fade: 1 - g.u }));
  return { zones, goals, meta };
}

// 撑开的那一截，线下面铺的一层坡面
function hillOf(seg, points, height) {
  if (seg.u < 0.02 || !seg.chapters.length) return null;
  const first = points.findIndex((p) => p.seg === seg);
  const own = points.filter((p) => p.seg === seg);
  let last = points[first - 1];
  let d = `M${f1(last.x)},${height} L${f1(last.x)},${f1(last.y)}`;
  for (const p of own) {
    d += curve(last, p);
    last = p;
  }
  d += ` L${f1(seg.to)},${f1(last.y)} L${f1(seg.to)},${height} Z`;
  return { key: seg.key, x: seg.from, width: seg.width, d, fade: seg.u * 0.9 };
}

const turnHalf = (narrow) => (narrow ? 26 : 50); // 菱形上面那行字的一半宽
// 每一章：小圆点或大菱形、上面的字、下面挂的插曲
function chapterMarks(frame, spot, height) {
  const { segs, over, left, right, anyOpen, width } = frame;
  const cutOff = (x, half) => over && (x - half < left + 2 || x + half > right - 2); // 半截露在边上的字不画
  const dots = [];
  const turns = [];
  const titles = [];
  const asides = [];
  const more = [];
  const taken = []; // 上面的字已经占了的地方
  const each = (draw) => segs.forEach((g) => g.chapters.forEach((c) => draw(g, c, spot(c))));
  each((g, c, { x, y }) => {
    if (c.turning && c.state !== "empty") {
      const next = segs[g.index + 1];
      const narrow = g.width < 120 || (next && next.width < 120);
      const half = turnHalf(narrow);
      turns.push({ chapter: c, x, y, narrow, fade: Math.max(g.u, next ? next.u : 0, 1 - anyOpen), cardX: clamp(x, 110, width - 110), cardY: y - 96 > 30 ? y - 96 : y + 28 });
      taken.push([x - half, x + half, y - 44]);
      return;
    }
    if (g.u <= 0.02) return;
    dots.push({ chapter: c, x, y, fade: g.show });
    if (c.state !== "done" || !c.rise || c.asides.some((q) => saysSame(q.text, c.title))) return;
    const text = titleOf(c);
    const half = textWidth(text, SIZE.label) / 2 + 3;
    const hit = taken.some(([a, b, ty]) => x - half < b && a < x + half && Math.abs(ty - (y - 34)) < 18);
    const ty = hit ? y - 52 : y - 34;
    taken.push([x - half, x + half, ty]);
    titles.push({ id: c.id, text, x, y: ty, fade: cutOff(x, half) ? 0 : g.show });
  });
  each((g, c, { x, y }) => {
    if (g.u <= 0.02 || !c.asides.length) return;
    const base = y + (c.turning ? 30 : 22);
    const bottom = height - 6;
    const fit = Math.max(1, Math.floor((bottom - base) / ASIDE_H));
    const room = c.asides.length > fit ? Math.max(1, Math.floor((bottom - base - 20) / ASIDE_H)) : fit;
    c.asides.slice(0, room).forEach((aside, n) => {
      const words = asideText(aside);
      asides.push({ aside, chapter: c, ...words, x, y: base + n * ASIDE_H, stem: n === 0 ? { y: y + 11, height: Math.max(0, base - y - 11) } : null, fade: cutOff(x, words.half) ? 0 : g.show, stemFade: g.show });
    });
    if (c.asides.length > room) more.push({ chapter: c, n: c.asides.length - room, x, y: base + room * ASIDE_H, fade: g.show });
  });
  return { dots, turns, titles, asides, more };
}

// 插曲说的就是章名那件事，上面不再写一遍
const saysSame = (aside, title) => aside.includes(title) || title.includes(aside) || (title.length >= 2 && aside.startsWith(title.slice(0, 2)));

// 还没写的：下一章的虚线圈、阶段卡里提的转折点、每张阶段卡的终点、终点后面的加号
function ahead(story, frame, points, endY, turns) {
  const { segs, anyOpen } = frame;
  const seg = segs.find((g) => g.pending);
  const last = points[points.length - 1];
  const next = seg ? { ...story.next, text: cut(story.next.label, LABEL.next), x: last.x, y: last.y, fade: Math.max(seg.u, seg.chapters.length ? 0 : 1, seg.width > 150 ? 1 : 0) } : null;
  let suggestion = null;
  const hint = story.last?.turns.find((x) => !x.written);
  if (seg && hint && !story.next.turning && (seg.u > 0.5 || seg.width > 190) && seg.to - 16 - last.x > 70) {
    suggestion = { text: hint.text, stageId: story.last.id, x: (last.x + seg.to - 16) / 2 + 6, y: last.y };
  }
  const ends = segs.filter((g) => g.lastOfStage).map((g) => {
    const isLast = g.index === segs.length - 1;
    const stage = story.stages.find((s) => s.id === g.stageId);
    const own = points.filter((p) => p.seg === g);
    const p = own[own.length - 1];
    const x = Math.max(g.to - 16, isLast && g.pending && p ? p.x + 36 : 0);
    const y = p ? p.y : endY;
    const done = !isLast || story.ended || story.finished;
    const room = sum(segs.filter((q) => q.stageId === g.stageId), (q) => q.width);
    const hidden = (!done && g.width < 240) || room < 150;
    const beforeEmpty = !isLast && !segs[g.index + 1].chapters.length;
    return { stage, x, y, done, road: p ? { from: p.x } : null, side: turnsAtEnd(g) ? "after" : isLast ? "last" : beforeEmpty ? "left" : "", fade: hidden ? 0 : 1 - anyOpen };
  });
  const marks = [...turns.map((d) => ({ x: d.x, half: turnHalf(d.narrow) })), ...(next ? [{ x: next.x, half: NEXT_HALF }] : []), ...(suggestion ? [{ x: suggestion.x, half: HINT_HALF }] : [])];
  fitEnds(ends, marks, frame.width);
  const tail = ends[ends.length - 1];
  const plus = story.ended && !story.finished && tail ? { x: tail.x + 34, y: tail.y } : null;
  return { next, suggestion, ends, plus };
}

// 终点上面那几行字往左、往右各占几成（和 stage-route.css 里挪的一样）
const END_SHARE = { "": [0.5, 0.5], last: [0.8, 0.2], after: [0.2, 0.8], left: [0.96, 0.04] };
const END_LEAST = 56; // 比这还窄就只写「① 终点」
const NEXT_HALF = 26;
const HINT_HALF = 20;

// 几个终点挨得近、紧跟在转折点或「还没定」后面时，字会叠在一起：最后一个右边空着就往右写，别的窄到放得下，放不下就只留「① 终点」。
// marks 是图上占着地方的 { x, half 往两边各占多少 }
function fitEnds(ends, marks, width) {
  ends.forEach((e, i) => {
    const before = ends[i - 1];
    const after = ends[i + 1];
    const walls = marks.filter((m) => m.x < e.x).map((m) => m.x + m.half).concat(before ? (before.x + e.x) / 2 : []);
    const left = e.x - Math.max(-Infinity, ...walls);
    const right = after ? (after.x - e.x) / 2 : width - e.x;
    const wide = textWidth(e.stage.ending || "", 13);
    const roomAt = (side) => Math.min(left / END_SHARE[side][0], after || side === "after" ? right / END_SHARE[side][1] : Infinity) - 4;
    if (e.side === "last" && roomAt("last") < wide && roomAt("after") > roomAt("last")) e.side = "after";
    const room = roomAt(e.side);
    if (!e.done && room < END_LEAST) e.fade = 0;
    e.bare = room < Math.min(END_LEAST, wide);
    e.most = room < wide ? room : 0;
  });
}

/** 压矮的那一条：一条矮曲线。reading 是正在看或正在写的那一章，在图上标出来；lit 是审核正亮着的几章。 */
export function layoutLow(story, width, reading, lit = []) {
  const rows = story.chapters;
  const step = (width - 150) / Math.max(1, rows.length + 1);
  const x = (i) => 12 + step * i;
  const top = Math.max(1, ...rows.map((c) => c.level));
  const y = (level) => 50 - (level * 22) / top;
  const points = [{ x: x(0), y: y(0) }, ...rows.map((c, i) => ({ x: x(i + 1), y: y(c.level), chapter: c }))];
  const labels = story.stages.flatMap((stage, i) => {
    const k = rows.findIndex((c) => c.stageId === stage.id);
    if (k < 0 && i < story.stages.length - 1) return [];
    return [{ stage, x: x(k >= 0 ? k + 0.5 : rows.length + 0.5) }];
  });
  const now = points.find((p) => p.chapter && p.chapter.id === reading);
  const glowing = points.filter((p) => p.chapter && lit.includes(p.chapter.id));
  return {
    start: points[0],
    lit: glowing.length ? { d: "M" + glowing.map((p) => `${f1(p.x)},${f1(p.y)}`).join(" L"), only: glowing.length === 1 ? glowing[0] : null } : null,
    roads: points.slice(1).map((p, i) => ({ d: `M${f1(points[i].x)},${f1(points[i].y)} L${f1(p.x)},${f1(p.y)}`, done: p.chapter.state === "done", lineId: p.chapter.state === "done" ? p.chapter.lineId : "" })),
    turns: points.filter((p) => p.chapter?.turning).map((p) => ({ id: p.chapter.id, x: p.x, y: p.y })),
    labels,
    now: now ? { ...now, textX: Math.min(width - 70, now.x + 62), textY: clamp(now.y - 10, 22, 36) } : null,
  };
}

