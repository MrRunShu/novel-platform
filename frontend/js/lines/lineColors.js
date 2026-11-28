// 线的颜色：一条线固定一种，由 serial（后端只增不复用的颜色序号，从 1 起）取。线库页、线库栏、总览卡、人物页都从这里取，不各算各的。
// 33 种 = 11 个色相 × 3 档深浅，避开金黄（金色只给 AI）；相邻序号色相和深浅错开，超过 33 循环。
const HUES = [350, 15, 30, 100, 145, 170, 195, 215, 250, 275, 305];
const TIERS = [
  [48, 62],
  [56, 46],
  [54, 33],
];

export function lineColor(serial) {
  const i = Math.max(0, (serial || 1) - 1);
  const slot = (i % 3) * HUES.length + ((i * 4) % HUES.length);
  const hue = HUES[slot % HUES.length];
  const [s, l] = TIERS[Math.floor(slot / HUES.length)];
  return { hue, color: `hsl(${hue} ${s}% ${l}%)` };
}

// 写在元素 style 里的一对 CSS 变量：--lc 是线色本身，--lh 是色相（浅底、深字都由样式表按它取 hsl）。
// prefix 用于同一处出现两条线的颜色（汇流的拼色点）：prefix="o" 得 --o-lc / --o-lh。
export function lineVars(serial, prefix = "") {
  const { hue, color } = lineColor(serial);
  const p = prefix ? `${prefix}-` : "";
  return `--${p}lc:${color};--${p}lh:${hue};`;
}
