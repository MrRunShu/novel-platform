// 选世界模板时页面和聊天都要说的话。
export const TEMPLATES = {
  all: "全部",
  count: (n) => `${n} 份`,
  search: "搜索流派或关键词",
  notFound: (q) => `没有找到「${q}」`,
  use: "使用",
  preview: "预览全部设定",
  previewTip: "整套设定铺开翻看，不写进书",
  useTip: "整套写进这本书",
  blank: "不用模板，从零开始",
};

// 简介的几栏，从上到下
export const ABOUT = { differs: "和相近的不同", world: "世界", hero: "主角", power: "力量怎么升", appeal: "读者爱看" };

// 作者自己存的模板都在这个大类里（名字、说明和别的大类一样由后端给）
export const OWN = "own";

// 说一句话让 AI 融合：方案在页面和聊天里都这么说
export const BLEND = {
  unsaved: "还没有写进书",
  adopt: "采纳，写进书",
  drop: "不要了",
  redo: "重来",
  redoHint: "哪里不对，补一句话让它重来",
  both: (alone) => (alone ? "按你的话改写" : "两边合写"),
  use: (name) => `用「${name}」的`,
};
