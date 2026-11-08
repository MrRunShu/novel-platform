// 章节规划各页共用的零件：流程条、建议位置取值、页面规格。
import { flowBar } from "../layout.js";

export const PLAN_FLOW = ["卷纲", "故事卡讨论", "故事卡审阅", "整卷一览"];

// value 与后端一致
export const POSITIONS = [
  { value: "", label: "不指定" },
  { value: "开头", label: "开头" },
  { value: "卷中部", label: "卷中部" },
  { value: "卷末尾", label: "卷末尾" },
];

// p（后端暂停内容）本步没用到，保留是为和 worldSpec 的调用形状一致，以后的页面会用 p.target 等。
export function planSpec(p, phase, doing, { now, tone, meta, ...rest } = {}) {
  return { phase, doing, tone, meta, progress: now === undefined ? undefined : flowBar(PLAN_FLOW, now), ...rest };
}
