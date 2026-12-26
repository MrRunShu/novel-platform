// 取数层自己要说的话：由后端给的东西拼成的卡片标题、改动以后的提示。用词照《界面用词表_第7轮》。
import { COMMON, circled } from "../labels/base.js";

export const INBOX = {
  adds: (kind, name, text) => `会加上${kind}「${name}」${text ? "：" + text : ""}`,
  suggestion: (text) => `可以这样改：${text}`,
  quote: (text) => `原文：${text}`,
  halted: (label) => `${label}停在半路`,
  failed: (label) => `${label}出错了`,
  plan: (n, old) => (old ? `重新分章：未写的 ${old} 章换成 ${n} 章` : `分成 ${n} 章`),
  stale: "分好以后剧情又改过，这一份不能采纳了。请忽略后重新规划。",
  span: (nth, from, to) => `${circled(nth)} ` + (from ? COMMON.stepsShort(from, to) : "步骤已改"),
  issue: [
    { key: "fix", text: "解决", effect: "重新推演这一步，再接回后面" },
    { key: "line", text: "留作故事线", effect: "线库里多一条候选" },
    { key: "ignore", text: "忽略", effect: "以后不再提" },
  ],
  push: "开始推演",
};

// 新开书停下来问的几种卡
export const OPENING = {
  kind: "开书",
  halted: "开书停在半路",
  failed: "开书出错了",
  handOver: "后面都交给 AI 吗？",
  handOverText: "剩下的问题由 AI 替你定，写好以后你再看。",
  handYes: "交给 AI",
  handNo: "接着问我",
};

export const SAID = {
  changed: "已改动",
  undone: "已撤销",
  undoTitle: "撤销这次改动？",
  undoLost: "会一起撤掉",
  undoKept: (names) => `${names} 撤不回去，会留着。`,
  nothing: "没有",
  noInsertFirst: "第一步的前面还不能插入。可以把第一步改成这件事。",
};
