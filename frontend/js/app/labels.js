// 外壳自己要说的话。用词照《界面用词表_第7轮》。

export const APP = {
  title: "小说写作",
  lost: "和后台断开了，正在重连…",
  toShelf: "回到书架",
};

export const REMOVING = {
  title: (name) => `删除「${name || "未命名"}」？`,
  chapterTitle: (no) => `删除第 ${no} 章？`,
  card: (chapters) => (chapters ? `这张卡的卡纲、阶段卡、剧情路线图，和 ${chapters} 章` : "这张卡的卡纲、阶段卡、剧情路线图"),
  volume: (cards, chapters) => ["本卷的卷纲", cards && `${cards} 张故事卡`, chapters && `${chapters} 章`].filter(Boolean).join("、"),
  chapter: (written) => (written ? "这一章的正文，和「这一章写什么」" : "「这一章写什么」"),
  kept: "人物、设定、故事线",
};

export const PROMOTE = {
  title: (name) => `把「${name || "未命名"}」升级为卷？`,
  input: { label: "卷名", placeholder: "可选" },
  yes: "升级",
};

// 聊天栏收起、展开时怎么叫这一页；也是输入框上面那个标签的前半截
export const PLACES = { world: "世界观", lines: "线库", card: "故事卡", volume: "卷纲" };

export const DESK = {
  newStory: { label: "故事卡", title: "新建故事卡" },
  otherCard: (name) => `「${name}」`,
  mergeTitle: "换成合好的一章？",
  mergeGone: (nos) => `原来的第 ${nos} 章，连正文一起`,
  merge: "换成这一章",
  nowDoing: (label) => `正在${label.replace(/^审核/, "审")}`,
  asNotes: "请按这几条意见修改。",
  alsoQuoted: (label) => `引用：${label}`,
  byNotes: (n) => `先改这 ${n} 条，再往下做`,
  left: (n) => `有 ${n} 处后来又改过，没有退回`,
  rewriteTitle: (no) => `重写第 ${no} 章？`,
  rewriteGone: "这一章现在的正文，你亲手改过的字也会盖掉",
  rewriteKept: "别的章、阶段卡、路线图",
  rewriteNote: "写好以后，在右边对话里「写好了」那一条上点「撤销」，能回到现在这一版。",
  rewrite: "重写",
  rewritten: (no) => `第 ${no} 章重写好了。要回原来那一版，在右边对话里点「撤销」`,
  chapter: (no, title) => `第 ${no} 章${title ? `「${title}」` : ""}`,
  outline: "卷纲",
};

// 定这一章的空框里先替他填好的字，从哪来
export const BOX = {
  from: { left: "上一章拆开时留下的，先替你放在这里。", broken: "上一回没有补完，你写的都在。" },
};

// 聊天栏最上面那个框：下一步
export const NEXT = {
  now: "正在",
  small: "下一步",
  yours: "等你定",
  go: "去做",
  here: "在下面",
  stop: "停",
  see: "去看",
  loading: "正在读取…",
  failed: "没读出来，等会儿再试",
  story: "先填梗概，建好这张卡",
  cards: { first_card: "写第一张故事卡", next_card: "写下一张故事卡" },
  firstStage: "定第一张阶段卡",
  nextStage: "定下一张阶段卡",
  edits: (n) => `看改好的 ${n} 处`,
  things: (n) => `定 ${n} 样新内容`,
  write: (n) => `写第 ${n} 章`,
  rewrite: (n) => `重写第 ${n} 章`,
  resume: (n) => `接着写第 ${n} 章`,
  draft: { stage: (n) => (n > 1 ? "下一张阶段卡" : "第一张阶段卡"), chapter: (n) => `第 ${n} 章写什么`, brief: (n) => `第 ${n} 章写什么`, turn: (n) => `第 ${n} 章的转折点怎么选` },
};
