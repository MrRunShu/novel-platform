// 外壳自己要说的话。用词照《界面用词表_第7轮》。
import { PHASES } from "../labels/base.js";

export const APP = {
  title: "小说写作",
  lost: "和后台断开了，正在重连…",
  toShelf: "回到书架",
  noVolumePage: "卷纲页还没有接上。可以先在侧栏里给这一卷加故事卡。",
  noLinePage: "线库还没有接上。",
};

export const REMOVING = {
  title: (name) => `删除「${name || "未命名"}」？`,
  chapterTitle: (no) => `删除第 ${no} 章？`,
  card: (chapters) => (chapters ? `这张卡的卡纲、阶段卡、剧情，和 ${chapters} 章` : "这张卡的卡纲、阶段卡、剧情"),
  volume: (cards, chapters) => ["本卷的卷纲", cards && `${cards} 张故事卡`, chapters && `${chapters} 章`].filter(Boolean).join("、"),
  chapter: (written) => (written ? "这一章的章纲和正文" : "这一章的章纲"),
  kept: "人物、设定、故事线",
};

export const DESK = {
  label: "等你处理的",
  phase: (text) => text || PHASES.thinking,
};

