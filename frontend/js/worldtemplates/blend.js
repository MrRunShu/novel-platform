import { BLEND } from "./labels.js";

// 融合方案里的一类照谁的："main" 用主的｜辅的模板 id 整类换成它的｜"both" 合写。纯函数，形状见接线对照 0.8。
export const sourceText = ({ main, aids }, from) => {
  if (from === "both") return BLEND.both(!aids.length);
  return BLEND.use(from === "main" ? main.name : aids.find((t) => t.id === from).name);
};

// 按来源分段：合写的最前，再是每份辅，主的最后；空的不要
export const bandsOf = (blend) =>
  ["both", ...blend.aids.map((t) => t.id), "main"].map((from) => ({ from, title: sourceText(blend, from), parts: blend.plan.parts.filter((p) => p.from === from) })).filter((b) => b.parts.length);
