// 八页共用小件的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。

// 每一页都会说的话：同一件事只有这一种说法
const DIGITS = ["", ..."一二三四五六七八九"];
// 一、十二、二十三；上百的写数字。后端的同一个写法在 storage/card_names.py
const inWords = (n) => (n > 99 ? ` ${n}` : (n < 10 ? "" : n < 20 ? "十" : DIGITS[Math.floor(n / 10)] + "十") + DIGITS[n % 10]);

export const COMMON = {
  aiWrote: "AI 写的",
  all: "全部",
  bookName: "书名",
  cardName: "卡名",
  current: "当前",
  fold: "收起",
  goWrite: "前往写作 ›",
  legend: "说明",
  mergeView: "合并视图",
  nextStep: "下一步",
  unsure: (n) => `${n} 样没确认`,
  unsureTip: "AI 写的，等你逐条确认 · 点击去看",
  original: "原文",
  fix: "改法",
  noChapter: "未分章",
  nothing: "暂无内容",
  openFolder: "打开文件夹",
  route: "剧情路线图",
  splitView: "拆分视图",
  stop: "停止",
  takeOut: "移除",
  save: "保存",
  saving: "正在保存…",
  create: "创建",
  creating: "正在创建…",
  cancel: "取消",
  close: "关闭",
  edit: "修改",
  rename: "改名",
  remove: "删除",
  quote: "引用",
  note: "批注",
  adopt: "采纳",
  ignore: "忽略",
  resume: "从中断处继续",
  busy: "正在处理…",
  loading: "正在读取…",
  retry: "重试",
  dismiss: "知道了",
  clear: "清空",
  undo: "撤销",
  see: "查看 ›",
  toSettings: "去设置 ›",
  unnamed: "未命名",
  usedSkills: (names) => `用了 Skill：${names.join("、")}`,
  noMatch: "无匹配结果",
  duplicate: "已存在同名的",
  required: "必填",
  optional: "可选",
  // 还没填的几栏的名字；填好的给 false：missing(!name && "名称", !intro && "简介")。都填好了是空字
  missing: (...names) => (names.some(Boolean) ? `缺少「${names.filter(Boolean).join("」「")}」` : ""),
  more: (n) => `还有 ${n} 条，请搜索`,
  step: (n) => `第 ${n} 步`,
  chapter: (n) => `第 ${n} 章`,
  nthCard: (n) => `故事${inWords(n)}`,
  nthVolume: (n) => `第 ${n} 卷`,
  chapters: (from, to) => (from === to ? `第 ${from} 章` : `第 ${from}–${to} 章`),
  chaptersShort: (from, to) => (from === to ? `章 ${from}` : `章 ${from}–${to}`),
  steps: (n) => `${n} 步`,
  today: "今天",
  yesterday: "昨天",
};

// 侧栏、总览、正文目录里的一张卡、一卷：没起名的写排第几和梗概。label 见 book/shapes.js 的 toTree
export const nodeName = ({ name, label, premise }) => name || [label, premise].filter(Boolean).join(" · ") || COMMON.unnamed;

// { 值: 字 } → 切换条、一排胶囊要的 [{ value, label }]
export const optionsOf = (labels) => Object.entries(labels).map(([value, label]) => ({ value, label }));

// 一步的几格，路线图、阶段卡、线库、卷纲都这么叫
export const STEP = { event: "变故", choice: "选择", result: "结果", extra: "新情况", noEvent: "这一步没有变故", unpushed: "未推演" };

const CIRCLED = [..."①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"];
// 第几张的编号：到 ⑳，再往后写 21、22
export const circled = (n) => CIRCLED[n - 1] || String(n);

// 阶段卡上的两格，字就是后端存的值
export const SLOW = "舒缓"; // 舒缓的阶段不设转折点
export const STAGE_PACES = ["紧凑", "平稳", SLOW].map((x) => ({ value: x, label: x }));

// 挑引用内容的小窗
export const REFS = {
  title: "引用内容",
  search: "搜伏笔、人物、势力、写过的事",
  seeds: "伏笔",
  people: "人物",
  factions: "势力",
  told: "写过的事",
  tiers: { main: "主要人物", minor: "次要人物", tool: "工具人" },
  none: (q) => `书里没有「${q}」。`,
  empty: "书里还没有能引用的。",
};

// AI 正在干的活写成一行：前半句是哪件活、到哪了，后半句是这会儿在做什么。加一种活在 JOBS 里加一行
export const PHASES = {
  event: "正在构思变故",
  choice: "正在构思选择",
  result: "正在构思结果",
  review: "正在审核",
  thinking: "正在构思",
  writing: "正在写正文",
  checking: "正在检查",
  revising: "正在修改",
  naming: "正在给阶段起名",
  updating: "正在更新设定",
  recap: "正在写这张卡的回顾",
};
// 开书要做的六件，和后端每一步的叫法（左边）对上：现在是第几件、在做什么
const OPENING_ALL = 6;
const OPENING = {
  找合适的世界模板: [1, "找合适的世界"],
  搭世界的底子: [1, "搭好这个世界"],
  想不一样的地方: [2, "想哪里和别人不一样"],
  改设定: [3, "把这一处写进设定"],
  检查设定有没有冲突: [4, "检查设定有没有打架"],
  改有冲突的设定: [4, "改打架的设定"],
  再检查一遍: [4, "再检查一遍设定"],
  处理旧特化加的设定: [4, "收拾换下来的设定"],
  处理世界观的确认: [4, "照你说的定下世界"],
  写主角: [5, "写主角"],
  处理主角的确认: [5, "照你说的定下主角"],
  想书名: [6, "想书名"],
  定书名: [6, "定书名"],
};
const CLOSING = ["checking", "naming", "recap"]; // 推完了在收尾，不是第几步的事
const OUTLINE = { stage: "正在起草阶段卡", another_turn: "正在想一个转折点", chapter: "正在想这一章写什么", brief: "正在补这一章写什么", turn: "正在想转折点怎么选" };
const JOBS = {
  push: (j) => (CLOSING.includes(j.phase) ? "推演收尾" : COMMON.step(j.n)),
  repush: (j) => `重新推演第 ${j.n} 步`,
  outline: (j) => OUTLINE[j.act] || "正在构思",
  newcomers: () => "正在看有没有书里还没有的人和东西",
  write: (j) => COMMON.chapter(j.n),
  write_many: (j) => `第 ${j.n} 章（共 ${j.of} 章）`,
  rewrite: (j) => `重写第 ${j.n} 章`,
  update: (j) => `补记第 ${j.n} 章的变化`,
  notes: (j) => `正在按 ${j.n} 条意见修改`,
  volume: () => "正在生成卷纲",
  blend: () => "正在出融合方案",
  opening({ step }) {
    const [n, doing] = OPENING[step] || [];
    return n ? `开书第 ${n} 件，共 ${OPENING_ALL} 件：${doing}` : "正在定世界观和主角";
  },
  promote: () => "正在升级为卷",
};
export function jobText(job) {
  const what = JOBS[job.kind]?.(job) || "AI 正在处理";
  return PHASES[job.phase] ? `${what} · ${PHASES[job.phase]}` : what;
}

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

// 作者在左边改过的几处：顶框右边那一段、清单、卡和输入框上的小标记
export const EDITS = {
  title: "最近的改动",
  name: "改动",
  idle: "暂无",
  failed: "没读出来",
  reading: "正在读",
  unread: "未读",
  read: "已读",
  fold: COMMON.fold,
  open: "查看改动清单",
  list: "清单",
  count: (n) => `${n > 999 ? "999+" : n} 处`,
  kind: { add: "新增", edit: "修改", del: "删除" },
  what: ({ kind, by_ai: byAi }) => (kind === "del" && byAi !== false ? "删除的 AI 内容" : EDITS.kind[kind]),
  state: { unread: "AI 未读", read: "AI 已读", direct: "直接改好" },
  cut: (total, n) => `共 ${total} 处，列出最近 ${n} 处`,
  legend: { solid: "新增、修改", hollow: "删除", dark: "AI 未读", light: "AI 已读、直接改好" },
  look: "定位",
  lookTip: "左边翻到这一处",
  undo: { add: "删除", edit: "撤销", del: "恢复" },
  before: (text) => `原来：${text}`,
  written: "AI 已按这一处写过，写好的内容不会自动改。",
  still: (what) => `仍要${what}`,
  more: (n) => `再显示 ${n} 处`,
  none: "改动已全部撤销，清单为空。",
  willCarry: (n) => `将带上 ${n}`,
  carried: (n) => `已带上 ${n}`,
  onSend: (n) => `发送时带上 ${n}`,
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
    ai: "AI 生成",
    aiAgain: "换一个",
    aiBusy: "AI 正在想…",
  },
  volume: { title: "新卷", premise: "本卷梗概", name: "卷名", nameHint: "可选" },
  book: { title: "新建小说", name: "书名", nameHint: "可选" },
  whereEnd: "放在这本书的最后",
  whereVolume: (name) => `放在「${name}」这一卷的最后`,
};

// 删书、卷、故事卡、章是真的删掉，写 final；别的删除、合并做完时底下会出来一个「撤销」（停多久见 app/notice.js），写 undo
export const REMOVE = {
  gone: "将同时删除",
  kept: "不受影响",
  undo: "做完以后 8 秒内可以撤销。",
  final: "删除后无法恢复。",
  action: { card: "删除故事卡", volume: "删除这一卷", chapter: "删除这一章", book: "删除小说" },
};

export const BROKEN = { title: "打不开", hint: "书的文件还在，没有被改动。" };

export const MARK = { ok: "达成", bad: "未达成", up: "有利", down: "不利" };

export const LINE = {
  none: "无故事线",
  search: "搜索故事线",
  create: "＋ 新建故事线",
  name: "名称",
  intro: "简介",
  introHint: "都必填，供 AI 推演时参考",
};
