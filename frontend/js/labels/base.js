// 八页共用小件的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。

export const COMMON = {
  save: "保存",
  cancel: "取消",
  close: "关闭",
  retry: "重试",
  loading: "正在读取…",
  unnamed: "未命名",
  required: "必填",
};

export const NAV = {
  label: "侧栏",
  shelf: "书架",
  collapse: "收起侧栏",
  expand: "展开侧栏",
  switchBook: "换一本书",
  currentBook: "现在这一本",
  newBook: "＋ 新建小说",
  pages: { overview: "总览", world: "世界观", lines: "线库", read: "正文" },
  story: "故事",
  storyToggle: "展开、收起「故事」",
  add: "新建",
  newCard: "新故事卡",
  newVolume: "新卷",
  volume: "卷",
  volumeToggle: "展开、收起这一卷",
  addInVolume: "在这一卷里新建故事卡",
  aiNamed: "AI 起的",
  aiNamedTip: "这个名字由 AI 生成，可以修改",
  more: "改名、删除",
  rename: "改名",
  remove: "删除",
  name: "名字",
  running: "AI 正在干活",
  waiting: (n) => `有 ${n} 件待处理`,
  state: { none: "未写", half: "进行中", done: "已完成" },
  unnamedTip: (premise) => `未命名 · 梗概：${premise}`,
  draftTip: "未创建",
  settings: "设置",
  noModel: "未连接",
  allBooks: "全部的书",
};

export const PANE = { chat: "AI 助手", openChat: "打开对话" };

// 新建：三种东西一份表，CreateForm 按 kind 取
export const CREATE = {
  card: {
    title: "新故事卡",
    premise: "故事梗概",
    premiseExample: "例：和真拿到一大笔钱，再也不想出门冒险",
    name: "卡名",
    nameHint: "可选，AI 将自动命名",
    submit: "创建",
    busy: "正在建…",
    ai: "AI 生成",
  },
  volume: { title: "新卷", premise: "本卷梗概", name: "卷名", nameHint: "可选", submit: "创建", busy: "正在建…" },
  book: { title: "新建小说", name: "书名", nameHint: "可选", submit: "创建", busy: "正在建…" },
  missing: (label) => `缺少「${label}」`,
  duplicate: "已经有一个叫这个的",
  whereEnd: "放在这本书的最后",
  whereVolume: (name) => `放在「${name}」这一卷的最后`,
};

export const REMOVE = {
  gone: "将同时删除",
  kept: "不受影响",
  final: "删除后无法恢复。",
  busy: "正在删…",
  action: { card: "删除故事卡", volume: "删除这一卷", book: "删除小说", line: "删除故事线", seed: "删除伏笔" },
};

export const BROKEN = { title: "打不开", hint: "书的文件还在，没有被改动。" };

export const MARK = { ok: "达成", bad: "未达成", up: "有利", down: "不利" };

export const LINE = {
  none: "无故事线",
  search: "搜索故事线",
  more: (n) => `还有 ${n} 条，请搜索`,
  noMatch: "没有匹配的故事线。",
  create: "＋ 新建故事线",
  name: "线名",
  intro: "一句话介绍",
  introHint: "线名和介绍都必填，供 AI 推演参考",
  submit: "创建",
  missing: (what) => `缺少「${what}」`,
};
