// 故事线的颜色表和自动配色。纯函数。
// ink：这种颜色当字色用时的深一档。麦秆、苔灰、陶土、枯苇原色当字太淡，方块和线用原色，字用 ink。
// auto：自动配色、选色用不用它。雾蓝、姜黄和「避开金黄、紫、蓝」冲突，表里留着是为了认旧数据，不再分给新线。
export const LINE_COLORS = [
  { name: "赤铜", color: "#A9713F", ink: "#8F5C2E", auto: true },
  { name: "青瓷", color: "#4E8C84", ink: "#3E7068", auto: true },
  { name: "橄榄", color: "#8A8A35", ink: "#6B6B22", auto: true },
  { name: "雾蓝", color: "#5F7F9E", ink: "#4B6783", auto: false },
  { name: "栗壳", color: "#6B4A35", ink: "#6B4A35", auto: true },
  { name: "麦秆", color: "#B5935A", ink: "#806431", auto: true },
  { name: "苔灰", color: "#8FA39B", ink: "#566C63", auto: true },
  { name: "深潭", color: "#3F6B73", ink: "#3F6B73", auto: true },
  { name: "草绿", color: "#7A8F4E", ink: "#5C6E36", auto: true },
  { name: "陶土", color: "#C08A6A", ink: "#8F5B3D", auto: true },
  { name: "姜黄", color: "#9A7B1F", ink: "#7A6014", auto: false },
  { name: "枯苇", color: "#A39A6B", ink: "#6F6741", auto: true },
];

export const NO_LINE_COLOR = "#A9A498"; // 没归线的路
export const NO_LINE_INK = "#636A63";

const same = (a, b) => a.toLowerCase() === b.toLowerCase();

// 这种线色当字色用什么；表里没有的颜色（旧数据）原样用
export function lineInk(color) {
  if (!color) return NO_LINE_INK;
  const hit = LINE_COLORS.find((c) => same(c.color, color));
  return hit ? hit.ink : color;
}

// 按 id 找线，带上当字色用的 ink
export const lineMap = (lines) => new Map(lines.map((l) => [l.id, { ...l, ink: lineInk(l.color) }]));

// 给新线挑颜色：先挑没用过的；都用过了挑用得最少的。used 是现有各条线的颜色。
export function nextLineColor(used = []) {
  const pool = LINE_COLORS.filter((c) => c.auto);
  const count = (c) => used.filter((u) => u && same(u, c.color)).length;
  return pool.reduce((best, c) => (count(c) < count(best) ? c : best)).color;
}
