// 卷纲页的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。剧情路线图自己的字在 labels/route.js。
import { COMMON } from "../labels/base.js";

export const VOLUME = {
  ...COMMON, // 每一页都一样的说法（保存、取消、修改……）
  tag: "卷",
  close: "收起卷纲",
  name: "卷名",
  states: { new: "刚建好", writing: "写作中", done: "已完成" },
  progress: (cards, done, last) => (cards ? `${cards} 张故事卡，写完 ${done} 张${last ? ` · 写到第 ${last} 章` : ""}` : "暂无故事卡"),
  demote: "撤销升级",
  demoteTip: "把这一卷变回一张单独的故事卡",
};

export const DEMOTE = {
  title: (name) => `撤销升级「${name}」？`,
  gone: "这一卷的卷名、本卷梗概、完结条件，和 AI 写的卷纲",
  kept: "卷里那张故事卡，它的剧情路线图和写好的章；它回到这本书的列表里",
  note: "改主意了，随时能从右边对话里的那一行撤销，卷和卷纲都会回来。",
};

export const PREMISE = {
  premise: "本卷梗概",
  ending: "完结条件",
  write: "写一句",
  noEnding: "未填写。例：主角达成什么，本卷即完结。",
};

// 整份卷纲那个框；每一格叫什么由后端给
export const CELLS = {
  open: "展开卷纲",
  title: "卷纲",
  about: "推演这一卷时 AI 照着这几格来。都能改；你改过的，AI 不再动。",
  empty: "未填写",
  stale: "过时了",
  staleTip: "它照着写的那一格后来改了。推这一卷之前 AI 会重写它；想自己定就改一下",
};

export const CARDS = {
  title: "故事卡",
  none: "还没有",
  count: (all, done, blank) => `${all} 张 · 写完 ${done} 张${blank ? `，${blank} 张未推演` : ""}`,
  mapTip: "开着：下面是整卷的剧情路线图；关上：下面换成看一张故事卡里面",
  mergeTip: "把这一排故事卡并成一条，看整卷的起伏",
  add: "＋ 新建故事卡",
  addCell: "故事卡",
  addFirst: "写第一张故事卡",
  draft: "未创建",
  draftText: "新故事卡落在这里",
  chapterBar: (done, total) => `写了 ${done} / ${total} 章`,
  tipMap: "点击走到图上这一段；再点一次查看阶段卡",
  tipOpen: "点击在下面查看阶段卡",
  tipUnpushed: "未推演，点击在下面查看",
  turnTip: (event, choice) => `两张之间的转折。变故：${event}${choice ? `。选择：${choice}` : ""}`,
  noTurn: "前一张推演以后才有转折",
  noLine: "这一截无故事线",
  lineTip: (name) => `${name} · 点击查看`,
  legendCards: "上面一排：这一卷的故事卡",
  legendRows: {
    road: "卡顶上加粗的一截：这几步所属的故事线；细灰线为无故事线",
    dot: "小图里的圆点：这张卡的每一个变故，颜色跟它的故事线",
    shape: "小图的起伏：达成往上，未达成往下；绿色的部分已写完",
    turn: "卡和卡之间：转折（前一张最后那个变故），下面是主角的选择",
  },
  legendMap: "下面：整卷的剧情路线图，图例在图上的「说明」里",
};

export const MAP = {
  meta: (steps, cards) => `${steps} 步 · ${cards} 张故事卡`,
  stages: "查看阶段卡",
  open: "打开故事卡 ›",
  whole: "整卷视图",
  back: "恢复大小",
  now: (chapter) => (chapter ? `当前 · 第 ${chapter} 章` : "当前"),
  step: (no, n) => `${no} 第 ${n} 步`,
  originSub: "这一卷开头，主角面临的问题",
  noEnding: "未填写",
};

export const PEEK = {
  label: "点开的故事卡",
  back: "‹ 前移",
  forward: "后移 ›",
  open: "打开故事卡",
  close: "收起，回到整卷的剧情路线图",
  progress: "进度",
  premise: "故事梗概",
  noPremise: "未填写。",
  stages: (n) => `阶段卡 · ${n} 张`,
  stagesHint: "点击查看",
  noStages: "暂无阶段卡",
  steps: (n) => `这张卡的每一步 · ${n} 步`,
  stepsHint: "点击步骤可前往修改",
  unchosen: "还没选",
  after: (no) => `接在第 ${no} 张后面，那里最后的转折`,
  hint: "未推演。请在故事卡页推演，完成后将显示在整卷的剧情路线图中。",
  done: (n) => `已完成，共 ${n} 章`,
  writing: (last, left) => `写到第 ${last} 章，剩余 ${left} 章`,
  planned: (n) => `未写，排了 ${n} 章`,
};

export const NEXT = {
  empty: ["这一卷暂无故事卡。", "填写第一张故事卡的梗概"],
  write: (no, name) => `接着写第 ${no} 张「${name}」`,
  wrote: (last, left) => ` · 写到第 ${last} 章，剩余 ${left} 章`,
  pushed: " · 推演完成，未写",
  push: (no, name) => `去推第 ${no} 张${name ? `「${name}」` : ""}`,
  pushSub: " · 前面的都已完成",
  allDone: (n) => `这一卷的 ${n} 张故事卡都已完成。`,
  allDoneSub: "继续本卷或开始下一卷",
  open: "打开故事卡",
  start: "开始推演",
  addNext: "写下一张故事卡",
  addVolume: "开下一卷",
};

export const NONE = { title: "这一卷的路还没开始走。", text: "先写第一张故事卡讲什么。推演以后，它的每一步会连成一条路，画在这里：圆点是变故，路是主角的选择和结果。" };
