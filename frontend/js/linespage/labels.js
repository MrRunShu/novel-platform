// 线库的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。
import { COMMON } from "../labels/base.js";
import { ROUTE } from "../labels/route.js";

export const CHAPTERS = { of: (chapters) => (chapters ? COMMON.chapters(...chapters) : "未分章") };

export const PAGE = {
  title: "线库",
  collapse: "收起线库",
  tabs: "线库的两类内容",
  lines: "故事线",
  seeds: "伏笔",
  openLines: (n) => `进行中 ${n} 条`,
  closedLines: (n) => `已完结 ${n} 条`,
  openSeeds: (n) => `未回收 ${n} 条`,
  closedSeeds: (n) => `已回收 ${n} 条`,
  pending: (n) => `待确认 ${n} 条 ›`,
  loading: "正在读取线库…",
};

export const LIST = {
  search: "搜索名称、介绍或人物",
  status: "状态筛选",
  open: "进行中",
  closed: "已完结",
  columns: { line: "故事线", trend: "剧情走向", now: "现在" },
  recent: "最近更新",
  newest: "最近更新在前，点击切换为最早更新在前",
  oldest: "最早更新在前，点击切换为最近更新在前",
  found: (closed, n) => `${closed ? "已完结" : "进行中"} · 找到 ${n} 条`,
  empty: "暂无故事线。点击右上「＋ 新建故事线」创建。",
  emptyClosed: "暂无已完结的故事线。打开一条线，选中最后一步，点「故事线在此完结」。",
  suggested: "AI 建议 · 待确认",
  suggestedNote: "采纳后加入线库；忽略则保留该问题。",
  candidate: "候选",
  candidateNote: "留着以后用的。选一张故事卡，就在那里用上。",
  useIn: "用在哪张卡",
  mini: (name, status) => `${name}的剧情走向：${status}`,
};

// 一条线现在怎么样：前一句醒目，后一句灰
export const lineStatus = ({ tier, steps, seen, idle }) => {
  const end = steps.at(-1)?.chapters;
  if (tier === "none") return { main: "暂无步骤", more: "可在剧情路线图中归入步骤" };
  if (tier === "fin") return { main: end ? `完结于第 ${end[1]} 章` : "已完结", more: `共 ${steps.length} 步` };
  const main = tier === "new" ? "已规划，未写" : idle === 0 ? "最新一章" : tier === "hot" ? `${idle} 章前` : `${idle} 章未出现`;
  return { main, more: `共 ${steps.length} 步` + (seen ? ` · 最近第 ${seen} 章` : "") };
};

export const FORM = {
  create: "新建故事线",
  edit: "修改故事线",
  color: "颜色",
  colorHint: "可选，已自动分配",
  currentColor: (name) => `${name}（当前）`,
};

export const DETAIL = {
  back: "全部故事线",
  prev: "上一条",
  next: "下一条",
  people: (names) => `相关人物：${names.join("、")}`,
  recolor: "更换颜色",
  reopen: "重新开启",
  more: "合并到其他故事线、删除故事线",
  merge: "合并到其他故事线…",
  remove: "删除故事线",
  mergeTitle: (name, into) => `把「${name}」并入「${into}」？`,
  mergeGone: "这条线的名称、介绍、颜色",
  mergeKept: (steps, into) => `${steps} 个步骤和它的伏笔（归入「${into}」）、已写的章节`,
  mergeDo: "合并",
  mergeInto: (name) => `将「${name}」并入哪条故事线？`,
  removeTitle: (name) => `删除「${name}」？`,
  removeGone: "这条线的名称、介绍、颜色，以及与其他故事线的关联",
  removeKept: (steps) => `${steps} 个步骤（变为无故事线）、已写的章节、伏笔（变为无故事线）`,
  seeds: "相关伏笔",
  seedsMeta: (n, open) => `${n} 条 · ${open} 条未回收`,
  allSeeds: "查看全部 ›",
  noSeeds: "暂无相关伏笔。可在「伏笔」中添加并关联到此故事线。",
  relations: "关联故事线",
  relationsMeta: (n) => `${n} 处`,
  noRelations: "暂无关联。选中图上的一步，可添加与其他故事线的关联。",
};

export const TRACK = {
  title: "剧情走向",
  meta: (steps, cards) => `${steps} 步 · ${cards} 张故事卡`,
  earlier: "上一屏",
  later: "下一屏",
  empty: "暂无步骤。可在故事卡页的剧情路线图中，将步骤归入此故事线。",
  overview: "整条线的小图，点击定位",
  gap: (n) => `隔 ${n} 章`,
  unwritten: "未写",
  writtenTo: (no) => `写到第 ${no} 章`,
  ended: "故事线在此完结",
  open: "进行中",
  unknownCard: "未知的故事卡",
  legendRows: {
    ...ROUTE.legendRows, // 和剧情路线图一样的几样
    hollow: "空心圆点、虚线的路：未写成章",
    dots: "一串小点：两步之间隔了很多章，短的 3～15 章，长的 16 章以上",
    end: "方块：故事线在此完结",
  },
};

// 和别的线的关系。short 写在步下面，long 写在「关联故事线」一栏
export const relationShort = ({ kind, incoming }, name) =>
  ({ hit: `和「${name}」交汇`, join: incoming ? `「${name}」并入` : `并入「${name}」`, spawn: incoming ? `由「${name}」引出` : `引出「${name}」` })[kind];
export const relationLong = ({ kind, incoming }, chapters) =>
  chapters + { hit: " · 交汇", join: incoming ? " · 并入本线" : " · 并入该故事线", spawn: incoming ? " · 引出本线" : " · 由本线引出" }[kind];

export const ACT = {
  goCard: "在剧情路线图中查看 ›",
  prev: "上一步",
  belongs: (name) => `此步归入「${name}」，在此与本线交汇。`,
  move: "移至其他故事线…",
  moveOut: "移出故事线",
  relate: "关联故事线",
  kinds: { hit: "交汇…", join: "并入…", spawn: "引出…" },
  tips: {
    hit: "两条故事线在这一步交汇，之后各自继续",
    join: "从这一步起，本线并入另一条故事线",
    spawn: "由这一步引出另一条故事线",
  },
  ask: { move: "移至哪条故事线？", hit: "与哪条故事线交汇？", join: "并入哪条故事线？", spawn: "引出哪条故事线？" },
};

export const SEED = {
  search: "搜索伏笔",
  status: "筛选",
  all: "全部",
  open: "未回收",
  closed: "已回收",
  add: "＋ 新建伏笔",
  byLine: "按故事线筛选",
  line: "故事线",
  allLines: "全部故事线",
  clearLine: "清除筛选",
  count: (n) => `${n} 条`,
  planted: "埋设",
  recovered: "回收",
  colors: "颜色：所属故事线",
  foldAll: "全部收起",
  unfoldAll: "全部展开",
  group: (n, open) => (open ? `${n} 条 · ${open} 条未回收` : `${n} 条 · 全部已回收`),
  noCard: "未分章",
  plan: (no) => `未回收 · 计划第 ${no} 章`,
  tiers: ["间隔较短", "间隔中等", "间隔较长"],
  distance: (n, tier) => `隔 ${n} 章 · ${tier}`,
  passed: (n) => `未回收 · 埋设后已过 ${n} 章`,
  recoveredIn: (no, text) => (text ? `第 ${no} 章：${text}` : `第 ${no} 章`),
  empty: "暂无伏笔。点击右上「＋ 新建伏笔」创建。",
  emptyOpen: "没有未回收的伏笔。",
  emptyClosed: "暂无已回收的伏笔。",
  close: "标记为已回收",
  changeClose: "修改回收章节",
  reopen: "取消回收",
  removeTitle: (text) => `删除伏笔「${text}」？`,
  removeGone: "这条伏笔的记录",
  removeKept: "正文、故事线",
  formNew: "新建伏笔",
  formEdit: "修改伏笔",
  text: "伏笔内容",
  plantedNo: "埋设章节",
  ofLine: "所属故事线",
  closedNo: "回收章节",
  how: "回收方式",
  notNumber: "章节请填写数字，例：12",
  notWritten: (no) => `第 ${no} 章未写，写成后才能记为埋设`,
  tooLate: (no) => `埋设章节不能晚于回收的第 ${no} 章`,
  tooEarly: (no) => `回收章节不能早于埋设的第 ${no} 章`,
};
