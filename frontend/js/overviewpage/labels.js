// 总览页的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。

const STATE = { none: "未写", half: "进行中", done: "已完成" };

export const OVER = {
  title: "总览",
  written: (chapters, words) => `全书已写 ${chapters} 章` + (words ? `，约 ${bigText(words)}字` : ""),
  waiting: "待处理",
  waitingUnit: "件",
  story: "故事",
  storyMeta: (cards, volumes) => `${cards} 张故事卡` + (volumes ? ` · ${volumes} 卷` : ""),
  volume: "卷",
  fold: "展开或收起此卷",
  state: STATE,
  empty: "暂无故事卡",
  addCard: "＋ 新故事卡",
  addVolume: "＋ 新卷",
  side: "本书的其他内容",
  world: "世界观",
  unit: "条",
  pending: (n) => `${n} 条待确认`,
  changed: "最近改动",
  lines: "故事线",
  open: (n) => `${n} 条进行中`,
  updated: "最近更新",
  atChapter: (no) => (no ? `第 ${no} 章` : STATE.none),
  read: "正文",
  wrote: "已写",
  chapter: "章",
  readAt: (no) => `读到第 ${no} 章`,
  goRead: "接着读 ›",
  unwritten: STATE.none,
  usage: "token 用量",
  today: "今天",
  total: (n) => `本书累计 ${n}`,
  tasks: { world: "世界观", push: "剧情推演", write: "正文写作", chat: "对话" },
};

// 12.8 万、3200：大数缩成万、亿。拆成数字和单位，页面上两种字号
export function bigNumber(n) {
  const [size, unit] = n >= 1e8 ? [1e8, "亿"] : n >= 1e4 ? [1e4, "万"] : [1, ""];
  const value = n / size;
  return { value: String(size === 1 ? n : Number(value.toFixed(value < 100 ? 1 : 0))), unit };
}
export function bigText(n) {
  const { value, unit } = bigNumber(n);
  return `${value} ${unit}`;
}

// 目录里一行右边写什么
export function rowMeta(node) {
  const { chapters = 0, planned_chapters: planned = 0, state } = node;
  if (node.type === "volume") return [node.children.length && `${node.children.length} 张故事卡`, chapters && `${chapters} 章`, STATE[state]].filter(Boolean).join(" · ");
  if (!chapters) return STATE[state === "none" ? "none" : state];
  return `${planned > chapters ? `${chapters}／${planned}` : chapters} 章 · ${STATE[state]}`;
}
