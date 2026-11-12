// 章节规划各页共用的零件：流程条、建议位置取值、页面规格。
import { flowBar } from "../layout.js";

export const PLAN_FLOW = ["卷纲", "故事卡讨论", "故事卡审阅", "整卷一览"];
export const CHAPTER_FLOW = ["讨论", "审阅", "存进这张卡"];
export const CARD_EDIT_FLOW = ["问询", "审阅", "覆盖这张卡"];

// 整卷一览和卡页面都要显示卡：标题就是正文第一行，详情里标题已单独显示，正文就不再重复这一行
export const cardTitle = (c) => c.title || "（无标题）";
export const cardPos = (c) => c.position || "不指定";
export function bodyWithoutTitle(c) {
  const lines = c.body.split("\n");
  const i = lines.findIndex((l) => l.trim());
  if (i >= 0 && lines[i].replace(/^#+\s*/, "").trim() === c.title) lines.splice(i, 1);
  return lines.join("\n").trim() || c.body;
}

// value 与后端一致
export const POSITIONS = [
  { value: "", label: "不指定" },
  { value: "开头", label: "开头" },
  { value: "卷中部", label: "卷中部" },
  { value: "卷末尾", label: "卷末尾" },
];

// p（后端暂停内容）本步没用到，保留是为和 worldSpec 的调用形状一致，以后的页面会用 p.target 等。
export function planSpec(p, phase, doing, { now, flow = PLAN_FLOW, tone, meta, ...rest } = {}) {
  return { phase, doing, tone, meta, progress: now === undefined ? undefined : flowBar(flow, now), ...rest };
}
