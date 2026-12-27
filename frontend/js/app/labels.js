// 外壳自己要说的话。用词照《界面用词表_第7轮》。

export const APP = {
  title: "小说写作",
  lost: "和后台断开了，正在重连…",
  toShelf: "回到书架",
};

export const REMOVING = {
  title: (name) => `删除「${name || "未命名"}」？`,
  chapterTitle: (no) => `删除第 ${no} 章？`,
  card: (chapters) => (chapters ? `这张卡的卡纲、阶段卡、剧情，和 ${chapters} 章` : "这张卡的卡纲、阶段卡、剧情"),
  volume: (cards, chapters) => ["本卷的卷纲", cards && `${cards} 张故事卡`, chapters && `${chapters} 章`].filter(Boolean).join("、"),
  chapter: (written) => (written ? "这一章的章纲和正文" : "这一章的章纲"),
  kept: "人物、设定、故事线",
};

export const PROMOTE = {
  title: (name) => `把「${name || "未命名"}」升级为卷？`,
  input: { label: "卷名", placeholder: "可选" },
  yes: "升级",
  person: "人物",
};

// 聊天栏收起、展开时怎么叫这一页；也是输入框上面那个标签的前半截
export const PLACES = { world: "世界观", lines: "线库", card: "故事卡", volume: "卷纲" };

export const DESK = {
  newStory: { label: "故事卡", title: "新建故事卡" },
  asNotes: "请按这几条意见修改。",
  alsoQuoted: (label) => `引用：${label}`,
  byNotes: (n) => `先改这 ${n} 条，再往下做`,
  left: (n) => `有 ${n} 处后来又改过，没有退回`,
  premise: "卡纲",
  paragraph: (chapter, n) => `第 ${chapter} 章 · 第 ${n} 段`,
  text: "正文",
  outline: "卷纲",
};
