// 剧情路线图的排布：纯函数，不碰页面元素，node 能直接测。故事卡页和卷纲页共用。
// 一步的结果存在这一步自己身上（step.result）。没有步的分区（还没推演的卡）按顺序也占一格；没有变故的步、一步都没有，都不报错。

export const GEO = {
  x0: 214, // 起点圆圈的 x
  top: -4,
  bottom: 276,
  height: 300,
  maxUnit: 64, // 高低一格最多这么多像素
  levelCap: 4,
  stub: 24, // 没选的选项那根灰短线的长度
  stubFirst: 26,
  stubGap: 24,
  firstZoneX: 8,
  emptyZone: 236, // 还没推演的卡占的宽度
  askWidth: 204, // 等你选的小面板
};

// result = { ok: 达成没有, text, tone: "good" | "bad" | null, extra }；tone 为空表示没有新情况
export function levelStep(result) {
  if (!result) return 0;
  const size = !result.tone ? 1 : (result.tone === "good") === result.ok ? 1.5 : 0.5;
  return result.ok ? size : -size;
}

// 离顶（底）越近走得越少，方向不变，所以几百步也不出界
export function nextLevel(level, result) {
  const d = levelStep(result);
  return d > 0 ? level + d * (1 - level / GEO.levelCap) : level + d * (1 + level / GEO.levelCap);
}

// 粗略字宽：西文 0.6 个字宽。页面上可以换成 canvas.measureText，签名不变
export const roughWidth = (text, px) => [...text].reduce((n, ch) => n + (ch.charCodeAt(0) < 256 ? 0.6 : 1), 0) * px;
export const cut = (text, n) => (text.length > n ? text.slice(0, n - 1) + "…" : text);

// 圆点上方的字：逗号处分两行，每行最多 12 字
function eventLines(step) {
  const label = step.event ? step.eventShort || cut(step.event, 20) : "";
  const at = label.indexOf("，");
  return [at > 0 ? cut(label.slice(0, at), 12) + "，" : "", cut(at > 0 ? label.slice(at + 1) : label, 12)];
}

// 分界线落在一步前面时的 x：在上一段路的末尾、这一步圆点上方的字之前。分区的左边界也是它
export const cutX = (node) => node.x - node.labelWidth / 2 - 12;

// 一段路画成什么样：ai = AI 推的还没确认（黄）｜hollow = 没写成章（空心）｜done = 实心。
// written 是 null 表示整张卡还没分章，画实心
export const roadState = (step) => (step.unconfirmed ? "ai" : step.written === false ? "hollow" : "done");

// 一步显示成第几步：外面给了 no（卷纲页写卡内第几步）就用它，否则按先后数
export const stepNumber = (steps, index) => steps[index].no ?? index + 1;

const ease = (u) => u * u * (3 - 2 * u);
export const roadY = (x1, y1, x2, y2, x) => y1 + (y2 - y1) * ease(Math.max(0, Math.min(1, (x - x1) / (x2 - x1))));

// 高低按 y=3u²-2u³ 走（和 roadY 同一条曲线），正好是这一条三次贝塞尔。两头水平，所以相邻两段接在一起没有折角
export const roadPath = (x1, y1, x2, y2) => {
  const t = (x2 - x1) / 3;
  return `M${x1} ${y1}C${x1 + t} ${y1} ${x2 - t} ${y2} ${x2} ${y2}`;
};

// 路下面两行字的位置：沿字的宽度取 9 处，放在路最低处往下 7px
function captionBox(x1, y1, x2, y2, cap, right) {
  const left = Math.round(Math.max(x1 + 32, (x1 + 32 + right - cap.width) / 2));
  let y = -Infinity;
  for (let k = 0; k <= 8; k++) y = Math.max(y, roadY(x1, y1, x2, y2, left + (cap.width * k) / 8));
  return { x: left, y: Math.round(y + 7), width: cap.width, height: (cap.choice ? 20 : 0) + (cap.result ? 20 : 0) + 4 };
}

// 两个分区之间夹着几个没有步的分区
function emptyBetween(order, fromId, toId) {
  if (!order) return [];
  const a = fromId == null ? -1 : order.indexOf(fromId);
  const b = toId == null ? order.length : order.indexOf(toId);
  return b > a ? order.slice(a + 1, b) : [];
}

/**
 * steps：按先后排好的步
 *   { id, stageId, event, eventShort, choice, choiceShort, result, pending, altCount }
 *   event 为空 = 没有变故的步；pending = AI 停在这一步等作者选；altCount = 没选的选项有几条。
 * options.zones：全部分区的 id，按顺序（卷纲页传这一卷全部故事卡的 id）。不传就只有带步的分区。
 * options.measure：(文字, 字号) => 宽度。
 * 返回 { nodes, tail, dividers, zones, width, height, origin }，坐标的原点是图的左上角，图高固定 GEO.height。
 */
export function layoutRoute(steps, options = {}) {
  const measure = options.measure || roughWidth;
  const order = options.zones || null;
  const used = new Set(steps.map((s) => s.stageId));
  const isEmpty = (id) => !used.has(id);
  const caption = (s) => {
    const choice = s.pending ? "" : cut(s.choiceShort || s.choice || "", 14);
    // 结果是一整段话：图上只写头一句，不然两步之间会被它撑开；全文在鼠标停上去和点开的地方看
    const result = s.pending || !s.result ? null : { ...s.result, text: cut((s.result.text || "").split(/[。！？\n]/)[0], 14) };
    const w = Math.max(choice ? measure(choice, 13) + 20 : 0, result ? measure(result.text || "", 13) + 20 : 0);
    return { choice, result, width: Math.ceil(w) + 10 };
  };
  const has = (c) => !!c && !!(c.choice || c.result);
  const nodes = [];
  let x = GEO.x0;
  let level = 0;
  let prevW = 0;
  steps.forEach((step, i) => {
    const prev = steps[i - 1];
    const newStage = i > 0 && prev.stageId !== step.stageId;
    const skipped = (i === 0 || newStage ? emptyBetween(order, prev ? prev.stageId : null, step.stageId) : []).filter(isEmpty);
    const [line1, line2] = eventLines(step);
    const labelWidth = step.event ? Math.ceil(Math.max(measure(line1, 13), measure(line2, 14), 70)) + 14 : 24;
    const cap = prev ? caption(prev) : null;
    const capW = has(cap) ? cap.width : 0;
    const len =
      Math.max(prev ? 176 : 150, capW + 68 + (newStage ? labelWidth / 2 + 6 : 0), prevW / 2 + labelWidth / 2 + 18 + (newStage ? 20 : 0)) +
      skipped.length * GEO.emptyZone;
    const to = prev && !prev.pending ? nextLevel(level, prev.result) : level;
    nodes.push({
      id: step.id, index: i, stageId: step.stageId, hasEvent: !!step.event, pending: !!step.pending,
      x: x + len, roadFrom: x, levelFrom: level, level: to, line1, line2, labelWidth, newStage, skipped,
      roadCaption: capW ? cap : null,
    });
    x += len;
    level = to;
    prevW = labelWidth;
  });

  // 最后一步后面也有一段路（选择、结果写在那里）
  const last = steps[steps.length - 1];
  const end = nodes[nodes.length - 1];
  let tail = null;
  if (last && !last.pending && (last.choice || last.result)) {
    const cap = caption(last);
    tail = { from: end.x, to: end.x + Math.max(150, cap.width + 60), caption: cap, level: last.result ? nextLevel(end.level, last.result) : end.level };
  }

  // 高低按这张图真实用到的上下限压进固定高度
  const levels = [0, ...nodes.flatMap((n) => [n.levelFrom, n.level]), ...(tail ? [tail.level] : [])];
  const hi = Math.max(...levels);
  const lo = Math.min(...levels);
  const unit = Math.min(GEO.maxUnit, (GEO.bottom - GEO.top - 134) / Math.max(1, hi - lo));
  const mid = (GEO.top + 86 + GEO.bottom - 48) / 2;
  const y = (l) => Math.round((mid - (l - (hi + lo) / 2) * unit) * 10) / 10;
  nodes.forEach((n) => {
    n.yFrom = y(n.levelFrom);
    n.y = y(n.level);
  });
  if (tail) {
    tail.yFrom = end.y;
    tail.y = y(tail.level);
    tail.path = roadPath(tail.from, tail.yFrom, tail.to, tail.y);
    tail.captionBox = captionBox(tail.from, tail.yFrom, tail.to, tail.y, tail.caption, tail.to);
  }
  const zoneStart = cutX;
  nodes.forEach((n, i) => {
    n.path = roadPath(n.roadFrom, n.yFrom, n.x, n.y);
    // 没选的几条：灰短线朝接下来那段路的反面摊开，最多画 3 根；角度是度
    const nextY = nodes[i + 1] ? nodes[i + 1].y : tail ? tail.y : n.y;
    const sign = nextY < n.y ? 1 : -1;
    n.stubs = [0, 1, 2].slice(0, n.pending ? 0 : steps[i].altCount || 0).map((k) => sign * (GEO.stubFirst + k * GEO.stubGap));
    if (n.roadCaption) {
      const right = (n.newStage ? zoneStart(n) - n.skipped.length * GEO.emptyZone : n.x) - 10;
      n.captionBox = captionBox(n.roadFrom, n.yFrom, n.x, n.y, n.roadCaption, right);
    }
    // 等你选：圆点右边一截虚线，接一个小面板
    if (n.pending) {
      const gap = Math.max(36, n.labelWidth / 2 + 10);
      n.ask = { lineTo: n.x + gap, x: n.x + gap, y: Math.max(GEO.top + 4, Math.min(n.y - 60, GEO.bottom - 200)), width: GEO.askWidth };
    }
  });

  let width = (end ? end.x : GEO.x0) + (steps.some((s) => s.pending) ? 300 : 140) + (tail ? Math.max(0, tail.to - tail.from - 90) : 0);

  // 分区：带步的从它第一步的左边界起；没有步的按顺序各占一格
  const zones = [];
  const push = (id, x0, empty) => zones.push({ id, x: x0, empty });
  nodes.forEach((n, i) => {
    if (i > 0 && !n.newStage) return;
    const start = zoneStart(n);
    n.skipped.forEach((id, k) => push(id, start - (n.skipped.length - k) * GEO.emptyZone, true));
    push(n.stageId, start, false);
  });
  const trailing = emptyBetween(order, end ? end.stageId : null, null).filter(isEmpty);
  trailing.forEach((id, k) => push(id, nodes.length ? width + k * GEO.emptyZone : GEO.firstZoneX + k * GEO.emptyZone, true));
  if (trailing.length) width = (nodes.length ? width : GEO.firstZoneX) + trailing.length * GEO.emptyZone;
  if (zones.length) zones[0].x = GEO.firstZoneX; // 第一个分区连起点一起包住
  zones.forEach((z, k) => {
    z.index = k;
    z.width = (zones[k + 1] ? zones[k + 1].x : width) - z.x;
    z.last = k === zones.length - 1;
  });

  // 能拖的分界线：两边都是带步的分区才有
  const dividers = nodes
    .filter((n) => n.newStage)
    .map((n) => ({ beforeStep: n.id, beforeIndex: n.index, stageId: n.stageId, x: zoneStart(n), movable: n.skipped.length === 0 }));
  return { nodes, tail, dividers, zones, width, height: GEO.height, origin: { x: GEO.x0, y: nodes.length ? nodes[0].yFrom : 150 } };
}

// 横向移动：把图上 target 挪到窗口正中，两头不越界。返回 translateX 的值（≤ 0）
export const panOffset = (target, contentWidth, viewWidth) => Math.max(Math.min(0, viewWidth - contentWidth), Math.min(viewWidth / 2 - target, 0));

// 收着的那条细路：图上的 x 换成百分比
export const miniPercent = (x, contentWidth) => Math.max(0, ((x - GEO.x0 + 30) / (contentWidth - GEO.x0 - 80)) * 100);

// 拖分界线时吸附：在第 first 到第 last 步（下标）里找离鼠标最近的一步，分界落在它前面
export function nearestCut(layout, first, last, mouseX) {
  let best = first;
  let gap = Infinity;
  for (let i = first; i <= last; i++) {
    const d = Math.abs(cutX(layout.nodes[i]) - mouseX);
    if (d < gap) {
      gap = d;
      best = i;
    }
  }
  return best;
}

// 一条分界线能拖到哪：左边那张卡至少留一步，右边那张卡也至少留一步。返回 [first, last]（分界落在哪一步前面的下标范围）
export function cutRange(layout, divider) {
  const at = divider.beforeIndex;
  const left = layout.nodes[at - 1].stageId;
  const right = layout.nodes[at].stageId;
  let first = at;
  while (first - 2 >= 0 && layout.nodes[first - 2].stageId === left) first--;
  let last = at;
  while (layout.nodes[last + 1] && layout.nodes[last + 1].stageId === right) last++;
  return [first, last];
}

// 细路：一步一截，故事卡页、卷纲页那两排格子顶上都画它。
// → [{ stepId, lineId, starts（一条线从这一截开始，这里写线名）, ends, again（这条线前面出现过，名字淡一点）,
//      room（线名最多能占几截：到下一个线名或末尾为止，免得两个名字压在一起） }]
export function lineRuns(steps, seen = new Set()) {
  const lineAt = (i) => steps[i]?.lineId || "";
  const runs = steps.map((step, i) => {
    const lineId = lineAt(i);
    const starts = !!lineId && lineAt(i - 1) !== lineId;
    const again = starts && seen.has(lineId);
    if (lineId) seen.add(lineId);
    return { stepId: step.id, lineId, starts, ends: !!lineId && lineAt(i + 1) !== lineId, again, room: 1 };
  });
  runs.forEach((run, i) => {
    const next = runs.findIndex((r, k) => k > i && r.starts);
    run.room = (next < 0 ? runs.length : next) - i;
  });
  return runs;
}

// 轮廓的点 → CSS 的 clip-path
export const clipPolygon = (points) => (points.length ? `polygon(${points.map(([x, y]) => `${x.toFixed(2)}% ${y.toFixed(2)}%`).join(",")})` : "none");

// 阶段卡格子里的小起伏。高低用整张卡算一遍，各格共用同一把尺；返回 0-100 的坐标，直接当 clip-path 或 SVG 用
export function stageSilhouette(layout, stageId, done = Infinity) {
  const all = layout.nodes.flatMap((n) => [n.levelFrom, n.level]).concat(0);
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  const y = (l) => 84 - ((l - lo) / (hi - lo || 1)) * 66;
  const own = layout.nodes.filter((n) => n.stageId === stageId);
  const k = own.length;
  if (!k) return { points: [], dots: [] };
  const upto = Math.min(k, Math.ceil(done));
  const points = [
    [0, 100],
    [0, y(own[0].levelFrom)],
  ];
  let last = own[0].levelFrom;
  for (let i = 0; i < upto; i++) {
    const n = own[i];
    points.push([((i + 0.06) / k) * 100, y(n.levelFrom)], [((i + 0.26) / k) * 100, y(n.level)], [((i + 1) / k) * 100, y(n.level)]);
    last = n.level;
  }
  const right = (Math.min(done, k) / k) * 100;
  points.push([right, y(last)], [right, 100]);
  return {
    points,
    dots: own.map((n, i) => ({ id: n.id, hasEvent: n.hasEvent, x: ((i + 0.65) / k) * 100, y: y(n.level) })).filter((d) => d.hasEvent),
  };
}

// 选中的几步是不是连着的（「归为一张阶段卡」要连续）
export function isContiguous(layout, ids) {
  const at = layout.nodes.filter((n) => ids.includes(n.id)).map((n) => n.index);
  return at.length > 0 && at[at.length - 1] - at[0] === at.length - 1;
}

// Shift 点：从上次点的那步连到这一步；Ctrl 点：只加减这一步。返回新的选中 id（按图上先后）
export function pickSteps(layout, picked, lastId, id, range) {
  const order = layout.nodes.map((n) => n.id);
  let next;
  if (picked.includes(id)) next = picked.filter((p) => p !== id);
  else if (range && lastId && order.includes(lastId)) {
    const a = order.indexOf(lastId);
    const b = order.indexOf(id);
    next = picked.concat(order.slice(Math.min(a, b), Math.max(a, b) + 1).filter((p) => !picked.includes(p)));
  } else next = picked.concat([id]);
  return order.filter((p) => next.includes(p));
}

// 线卡放哪：在鼠标周围试 6 个位置，挑压住文字最少的。view、card、labels 都是 { x, y, width, height }，同一个坐标系
export function placeLineCard(mouse, card, view, labels) {
  const fit = ([px, py]) => {
    const x = Math.max(view.x + 8, Math.min(px, view.x + view.width - 30 - card.width));
    const y = Math.max(view.y + 38, Math.min(py, view.y + view.height - 52 - card.height));
    let covered = 0;
    for (const q of labels) {
      const ox = Math.min(x + card.width, q.x + q.width) - Math.max(x, q.x);
      const oy = Math.min(y + card.height, q.y + q.height) - Math.max(y, q.y);
      if (ox > 0 && oy > 0) covered += ox * oy;
    }
    return { x, y, covered };
  };
  const right = mouse.x + 16;
  const left = mouse.x - 16 - card.width;
  const below = mouse.y + 18;
  const above = mouse.y - 18 - card.height;
  const tries = [
    [right, below],
    [right, above],
    [left, below],
    [left, above],
    [right, mouse.y + 70],
    [right, mouse.y - 70 - card.height],
  ].map(fit);
  return tries.reduce((best, t) => (t.covered < best.covered ? t : best));
}
