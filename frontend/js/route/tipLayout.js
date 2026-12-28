// AI 提议改图的几条（加一章、删一章、几章合成一章、立一个转折点）画在哪。纯函数，stageLayout.js 算好一帧以后调它。
// 撑开的一截画出改成什么样、旁边一块牌子写清楚；合着的一截只有一枚小圆牌。牌子都要点得到，不压着图上别的字。
import { ROUTE_REVIEW } from "../labels/stageRoute.js";
import { cut } from "./stageStory.js";
import { textWidth } from "./textWidth.js";

const ROW = 24;
const LABEL = { h: 22, top: 60, size: 12, frame: 58 };
const CHIP = { h: 22, top: 34 };
const FOOT = 26; // 最底下「第几章到第几章」那一行
const REACH = { add: 14, turn: 24, drop: 18, merge: 20 }; // 图形往上占多高，牌子的虚线接到那里

const box = (x0, x1, y0, y1) => ({ x0, x1, y0, y1 });
const around = (x, half, y, h) => box(x - half, x + half, y, y + h);
const clamp = (x, low, high) => Math.max(low, Math.min(high, x));

// 图上已经有字、有记号的地方
function takenBy(frame, points, height) {
  const seen = (x) => (x.fade ?? 1) > 0.03;
  const list = [];
  const put = (...boxes) => list.push(...boxes);
  points.slice(1).forEach((p, i) => put(box(points[i].x, p.x, Math.min(points[i].y, p.y) - 4, Math.max(points[i].y, p.y) + 4)));
  for (const d of frame.turns) put(around(d.x, 22, d.y - 22, 44), ...(seen(d) ? [around(d.x, d.narrow ? 26 : 50, d.y - 44, 18)] : []));
  for (const d of frame.dots.filter(seen)) put(around(d.x, 18, d.y - 18, 30), ...(d.chapter.state === "done" ? [] : [around(d.x, 46, d.y - 36, 18)]));
  for (const t of frame.titles.filter(seen)) put(around(t.x, textWidth(t.text, 12.5) / 2 + 3, t.y, 18));
  for (const a of frame.asides.filter(seen)) put(around(a.x, a.half, a.y, 38));
  for (const m of frame.more.filter(seen)) put(around(m.x, 20, m.y, 22));
  if (frame.next && seen(frame.next)) put(around(frame.next.x, frame.next.turning ? 50 : 34, frame.next.y - (frame.next.turning ? 44 : 34), 18), around(frame.next.x, 16, frame.next.y - 16, 32));
  if (frame.suggestion) put(around(frame.suggestion.x, 38, frame.suggestion.y - 20, 58));
  for (const e of frame.ends) {
    put(around(e.x, 11, e.y - 11, 22));
    if (!seen(e)) continue;
    const wide = Math.max(44, Math.min(e.most || 130, textWidth(e.stage.ending || "", 13)));
    const right = { last: 0.2, after: 0.8, left: 0.04 }[e.side] ?? 0.5;
    put(box(e.x - wide * (1 - right), e.x + wide * right, e.y - 52, e.y - 12));
  }
  if (frame.plus) put(around(frame.plus.x, 18, frame.plus.y - 18, 36));
  if (seen(frame.start)) put(box(frame.start.x - 134, frame.start.x + 12, frame.start.y - 54, frame.start.y + 24));
  put(box(-Infinity, Infinity, height - FOOT, height));
  return list;
}

const hits = (list, b, gap = 4) => list.some((o) => b.x0 < o.x1 + gap && o.x0 - gap < b.x1 && b.y0 < o.y1 + 2 && o.y0 - 2 < b.y1);

// 牌子放哪一行：先找上面空着的，再找下面的；实在没有，就只躲开别的牌子（它有底色，压得住字）
function seat(x, half, rows, h, taken, mine) {
  const free = (y, list) => !hits(list, around(x, half, y, h));
  return rows.find((y) => free(y, taken) && free(y, mine)) ?? rows.find((y) => free(y, mine)) ?? rows[0];
}
const range = (from, to, step) => Array.from({ length: Math.max(0, Math.floor((to - from) / step) + 1) }, (_, i) => from + i * step);

/**
 * tips 是 [{ id, op: add｜drop｜merge｜turn, chapterIds, what }]。
 * → { shapes: [{ id, op, x, y, width, height, fade }] 撑开的一截上画的图形,
 *     labels: [{ id, op, x, y, text, short 合着时那一枚, width, fade }], stems: [{ id, d, fade }] 牌子到图上的虚线,
 *     dots: [{ id, x, y, to 合成一章时到哪, fade }] 合着的一截上标在哪 }
 */
export function layoutTips(tips, { story, frame, points, spotOf, height }) {
  const out = { shapes: [], labels: [], stems: [], dots: [] };
  if (!tips.length) return out;
  const taken = takenBy(frame, points, height);
  const mine = [];
  const order = story.chapters.map((c) => c.id);
  const segOf = (id) => frame.segs.find((g) => g.chapters.some((c) => c.id === id));
  const placed = tips.map((tip) => ({ tip, own: tip.chapterIds.filter((id) => order.includes(id)).sort((a, b) => order.indexOf(a) - order.indexOf(b)) }))
    .filter(({ tip, own }) => own.length >= (tip.op === "merge" ? 2 : 1))
    .map(({ tip, own }) => ({ tip, ...anchor(tip.op, own, { frame, points, spotOf, segOf }) }))
    .sort((a, b) => a.x - b.x);

  for (const { tip, seg, x, y, shape } of placed) {
    if (seg.show <= 0.02) continue;
    out.shapes.push({ id: tip.id, op: tip.op, fade: seg.show, ...shape });
    taken.push(box(shape.x - shape.width / 2, shape.x + shape.width / 2, shape.y - shape.height / 2, shape.y + shape.height / 2));
  }
  for (const { tip, seg, x, y, shape, numbers } of placed) {
    const wide = seg.show > 0.02;
    const fade = wide ? seg.show : clamp(1 - seg.u / 0.45, 0, 1);
    if (!wide) out.dots.push({ id: tip.id, x: tip.op === "merge" ? shape.x - shape.width / 2 + 19 : x, to: tip.op === "merge" ? shape.x + shape.width / 2 - 19 : null, y, fade });
    if (x < frame.left + 8 || x > frame.right - 8) continue;
    const text = ROUTE_REVIEW.tip[tip.op](numbers, cut(tip.what || "", 9));
    const half = wide ? (textWidth(text, LABEL.size) + LABEL.frame) / 2 : CHIP.h / 2;
    const low = Math.max(seg.from, frame.left) + half + 4;
    const lx = clamp(x, low, Math.max(low, Math.min(seg.to, frame.right) - half - 4));
    const top = y - (wide ? REACH[tip.op] : 8);
    // 撑开时从最上面一行排起，离章名远；合着时没有章名，贴着路
    const above = wide ? range(LABEL.top, top - LABEL.h - 6, ROW) : range(CHIP.top, top - CHIP.h - 8, ROW).reverse();
    const below = range(y + (wide ? 34 : 18), height - FOOT - LABEL.h, ROW);
    const ly = seat(lx, half, [...above, ...below], LABEL.h, taken, mine);
    mine.push(around(lx, half, ly, LABEL.h));
    const up = ly < y;
    const from = up ? ly + LABEL.h : ly;
    // 虚线碰到字就停在字边上，不从字上划过去
    const between = taken.filter((b) => b.x0 < x && x < b.x1 && (up ? b.y0 > from - 2 && b.y0 < top : b.y1 < from + 2 && b.y1 > y + 20));
    const to = up ? Math.min(top, ...between.map((b) => b.y0 - 1)) : Math.max(y + (wide ? REACH[tip.op] : 8), ...between.map((b) => b.y1 + 1));
    out.labels.push({ id: tip.id, op: tip.op, x: lx, y: ly, text, short: wide ? "" : ROUTE_REVIEW.short[tip.op], fade });
    out.stems.push({ id: tip.id, d: `M${lx.toFixed(1)},${from.toFixed(1)} L${x.toFixed(1)},${to.toFixed(1)}`, fade });
  }
  return out;
}

// 指着图上哪一点，和撑开时画成什么
function anchor(op, own, { frame, points, spotOf, segOf }) {
  const first = spotOf(own[0]);
  const last = spotOf(own.at(-1));
  const seg = segOf(own[0]);
  const numbers = [own[0], own.at(-1)].map((id) => points.find((p) => p.chapter?.id === id).chapter.no);
  if (op === "merge") {
    const x = (first.x + last.x) / 2;
    const y = Math.min(first.y, last.y);
    return { seg, x, y, numbers, shape: { x, y: (first.y + last.y) / 2, width: last.x - first.x + 38, height: Math.abs(first.y - last.y) + 38 } };
  }
  if (op !== "add") return { seg, ...first, numbers, shape: { ...first, width: 34, height: 34 } };
  // 加在它后面：到下一个点的正中间；后面是另一截、或者没有了，就往后一点点
  const next = points[points.findIndex((p) => p.chapter?.id === own[0]) + 1];
  const near = next && next.seg === seg ? next : { x: first.x + Math.min(66, 2 * (seg.to - first.x) - 4), y: first.y };
  const spot = { x: (first.x + near.x) / 2, y: (first.y + near.y) / 2 };
  return { seg, ...spot, numbers, shape: { ...spot, width: 24, height: 24 } };
}
