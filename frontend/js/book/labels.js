// 取数层自己要说的话：聊天记录里的几种行、改动以后的提示。用词照《界面用词表_第7轮》。

// 聊天记录里程序说的那几种
export const CHAT = {
  started: (label) => `开始了 · ${label}`,
  skills: (names) => (names.length ? `查过技巧：${names.join("、")}` : "查过技巧，没有合适的"),
  unanswered: "没有回答",
  stopped: "已停止",
  summarized: "较早的内容已压缩为摘要",
  workingOn: "AI 正在处理",
  working: { read_content: "正在读取", find_skills: "正在查技巧", ask_user: "正在整理问题" },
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
