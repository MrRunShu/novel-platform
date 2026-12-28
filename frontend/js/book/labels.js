// 取数层自己要说的话：聊天记录里的几种行、改动以后的提示。用词照《界面用词表_第7轮》。

// 聊天记录里程序说的那几种
export const CHAT = {
  started: (label) => `开始了 · ${label}`,
  skills: (names) => (names.length ? `查过技巧：${names.join("、")}` : "查过技巧，没有合适的"),
  skillOff: (names, why) => `Skill「${names.join("」「")}」${why}，这次没有用上`,
  unanswered: "没有回答",
  stopped: "已停止",
  summarized: "较早的内容已压缩为摘要",
  workingOn: "AI 正在处理",
  working: { read_content: "正在读取", find_skills: "正在查技巧", ask_user: "正在整理问题" },
};

// AI 起草、等他定的四种卡：标签、标题。draft 见接线对照，title 是后端写的那一句
export const IDEAS = {
  stage_card: ({ no, stage }, title) => ({ label: "阶段卡 · AI 起草", title: stage ? title : no > 1 ? "定下一张阶段卡" : "定第一张阶段卡" }),
  chapter_ideas: ({ no }) => ({ label: "定这一章", title: `第 ${no} 章写什么？`, ai: true }), // 他自己写的那一边不算 AI 的，见 ChatDock
  chapter_brief: ({ no }) => ({ label: "定这一章", title: `第 ${no} 章写什么` }),
  turning_point: ({ no }) => ({ label: "转折点", title: `第 ${no} 章：出了什么事，怎么选？` }),
};

// 照意见改正文：改好了等他看的，和正在改的；定这一章时 AI 正在写的
export const FIXED = { tab: "改好了", label: "修改正文", title: (n) => `改好了 ${n} 处，看过再采用`, no: "都不要" };
export const FIXING = { tab: "正在改", label: "修改正文", finding: "正在看要改哪几处", checking: "正在看别处对不对得上", revising: "正在改" };
export const FILLING = { tab: "正在写", label: "定这一章", brief: "正在把你写的补完整", chapter: "正在想三条主意" };

export const CLASH_NAME = "会对不上"; // 照他的话改过的意见：这样改，别处哪里对不上

export const SAID = {
  changed: "已改动",
  undone: "已撤销",
  undoTitle: "撤销这次改动？",
  undoLost: "会一起撤掉",
  undoKept: (names) => `${names} 撤不回去，会留着。`,
  nothing: "没有",
};
