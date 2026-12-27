// 聊天栏的界面文字。换说法只改这里；用词照《界面用词表_第7轮》。
import { whenText } from "../ui/when.js";
import { BLEND } from "../worldtemplates/labels.js";

export const PANEL = {
  label: "AI 助手",
  close: "收起对话",
  log: "对话记录",
  toEnd: "回到最新",
  empty: "新对话。不包含其他对话的内容，仍可读取本书的设定和剧情。",
};

export const SESSIONS = {
  just: "刚刚",
  untitled: "新对话",
  switch: "切换对话",
  all: "全部对话",
  add: "＋ 新对话",
  search: "搜索对话内容",
  none: "暂无对话",
  name: "对话名称",
  removeTitle: (name) => `删除对话「${name}」？`,
  removeGone: "这个对话里说过的话",
  removeKept: "已写入书中的内容",
  me: "我",
  ai: "AI",
  pages: { world: "世界观", volume: "卷纲页", card: "故事卡页", lines: "线库" },
};

export const ROW = {
  thinking: "AI 正在想",
  thought: (seconds) => (seconds ? `已思考 ${duration(seconds)}` : "已思考"),
  quote: (text) => `引用：${text}`,
  broken: "这条消息无法显示。",
  queued: "推完这一步就看",
  more: "更多操作",
  tools: { rewind: "退回到这里", fork: "从这里分叉" },
  undone: "已撤销",
  reask: "重选",
  reaskTip: "回到这一问，重新选",
  undoAll: "全部撤销",
  before: "改前",
  after: "改后",
  empty: "（空）",
  stopping: "正在停止…",
  stopTip: { push: "停止后保留已推演的步，正在构思的这一步不保留", other: "停止后保留已完成的内容" },
};

export const REPORT = {
  sections: { changed: "已更改", picked: "AI 代选", solved: "AI 已处理", added: "已入库", kept: "未更改" },
  allOf: "查看全部",
  all: (n) => `共 ${n} 处，查看全部`,
};

export const REASK = {
  title: (text) => `回到「${text}」重新选？`,
  gone: "这一问的答案，和它后面 AI 跟着写的、改的",
  kept: "你亲手写的、改过的，和「我的要求」",
  submit: "回去重选",
};

export const REWIND = {
  title: "退回到这句话之前？",
  goneLabel: "将移除",
  gone: "这句话和之后的对话；AI 在此期间对本书的修改一并撤销",
  kept: "剧情路线图",
  note: "原话会放回输入框。",
  submit: "退回",
};

export const DOCK = {
  tab: "待处理",
  errorTab: "出错",
  unfold: "展开 ›",
  more: (n) => `还有 ${n} 件待处理 ›`,
  // 后端没给 label 时，按卡的种类写
  kind: { confirm: "确认", question: "问题", proposal: "建议", batch: "新内容", template: "问题", blend: `融合方案 · ${BLEND.unsaved}`, error: "" },
  progress: (n, of) => `${n} / ${of}`,
  aiTab: "AI 建议",
  skipped: (label) => `${label} · 没有填`,
  busy: (doing) => `正在${doing}，好了才能定`,
};

export const CARD = {
  skip: "跳过",
  own: "自行填写",
  ownHint: "输入你的做法",
  submit: "提交",
  changes: "将更改",
  keeps: "不受影响",
  reason: "原因（可选）",
  why: (text) => `推荐：${text}`,
  note: "附一句话（可选）",
  pickedYes: (yes, n, m = 0) => [(n || !m) && `${yes} ${n} 样`, m && `${m} 样让 AI 改`].filter(Boolean).join("，"),
  ignoreAll: "全部忽略",
  talkLead: "哪样想改，点那段字写一句",
  writeNote: "修改",
  changeNote: "修改",
  takeBack: "要回来",
  noneOf: "都不要",
  notePlaceholder: "想怎么改",
  noteFor: (name) => `对「${name}」的意见`,
  noteOn: (of, name, text) => `${of ? `${of}的` : ""}${name}：${text}`,
  revise: (said) => `下面这几样请按我的意见改，改好再给我看：\n${said.map((x) => `- ${x}`).join("\n")}`,
  group: { setting: "设定", person: "人物", line: "故事线", resource: "资源", stage: "阶段卡", paragraph: "正文" },
  detail: { what: "内容", why: "产生原因", adopted: "采纳后", ignored: "忽略后" },
};

// 问「想写什么样的世界」那张卡；和世界观页一样的话在 worldtemplates/labels.js
export const TEMPLATE = {
  groups: "先挑一个大类，再看这一类里的几份。",
  empty: "暂无模板。可以从零开始，或者直接说说想写的世界，由 AI 起草。",
  inGroup: (name, n) => `「${name}」里有 ${n} 份，想看哪一份？`,
  found: (q, n) => `「${q}」找到 ${n} 份，想看哪一份？`,
  notFoundText: "换一个词，或者先挑一个大类；也可以直接说说想写的世界，由 AI 起草。",
  more: (n) => `还有 ${n} 份，在左边看 ›`,
  moreGroups: (n) => `还有 ${n} 个大类，在左边看 ›`,
  use: "使用这一份",
  backToList: "‹ 换一份看",
  backToGroups: "‹ 换一个大类",
  find: "搜索",
};

// 融合方案那张卡
export const MIX = { adoptHint: "写进去的先是待确认，可以撤销", see: "在蓝本里看每一类怎么来 ›" };

// AI 起草、等他定的三种卡
export const IDEA = {
  cells: { name: "名字", situation: "处境", goal: "阶段目标", pace: "节奏", ending: "结尾", refs: "引用内容", turns: "转折点" },
  lastDone: (name) => (name ? `上一段「${name}」写完了，主角的变化：` : "上一段写完了，主角的变化："),
  from: "开始",
  to: "写完",
  lastEnding: "上一段的结尾",
  lastOutcome: "上一段的目标怎么样了",
  stageHint: "只需确定当前阶段，后续阶段届时再定。点击文字可修改。",
  endingHint: "可不填，写到后面再定",
  addRef: "＋ 添加",
  dropRef: (name) => `去掉「${name}」`,
  refsHint: "写作这一阶段时必定用到；未列入的由 AI 按需查阅。",
  noRefs: "可指定这一阶段必须用到的人物或旧事。",
  another: "换一个",
  turnHint: "写一个转折点",
  turnNote: "AI 建议，可删去，不影响写作。",
  noTurn: "本阶段不设转折点。",
  askTurn: "由 AI 建议",
  writeTurn: "自己写",
  addTurn: "加上",
  dropTurn: "不要",
  opinion: "修改意见",
  stageOpinion: "修改意见，例：大场面过多",
  turnOpinion: "修改意见，例：都太稳妥了",
  redo: "提交，AI 据此重新起草",
  said: (text) => `已照你的意见重排：${text}`,
  settle: "确定",
  finish: "结束这张故事卡",
  finishTip: "不再往下写新的阶段，这张故事卡到这里结束",
  // 这一章写什么
  ideasHint: "可以多选；点击文字可修改。确认后开始写作。",
  ideaLabel: (n) => `第 ${n} 条`,
  goalKind: "阶段目标",
  othersView: "他人视角",
  viewOf: (name) => `${name}视角`,
  uses: (type, name) => `${{ seed: "用上伏笔", person: "用上旧人", entry: "用上设定" }[type] || "用上写过的事"}：${name}`,
  endsStage: "写完这一章，这个阶段就完了",
  writeTurning: "这一章写转折点",
  writeTurningHint: "阶段卡里定的。选了，写之前会先停下来问你怎么选。",
  ownHint: "自行填写本章内容，或填写修改意见",
  endHere: "这个阶段到这里结束",
  endHereTip: "不再往下写这个阶段，接着定下一张阶段卡",
  swap: "换一批",
  swapTip: "没选中的换成新的；上面那格写了意见，就按意见提",
  write: "确认并写作",
  // 转折点
  what: "出了什么事",
  turnPickHint: "所选即为后文走向。点击文字可修改。",
  wayLabel: (n) => `第 ${n} 种选法`,
  effectLabel: (n) => `第 ${n} 种会怎样`,
  ownWay: "填写其他选择",
  pickFirst: "请先选择",
  writeThis: "按此写作",
  noTurning: "先不写转折点",
  noTurningTip: "收走这张卡，回到「这一章写什么」。收走以后不能找回",
};

// 新建故事卡
export const STORY = {
  hint: "只有梗概必填。左边会跟着显示你正在填的。",
  premise: "梗概",
  premiseHint: "（必填）这张卡讲一个什么故事",
  premiseExample: "一句话也行，一大段也行",
  name: "卡名",
  nameHint: (called) => `（可不填，不填叫「${called}」）`,
  scenes: "想看的场景",
  scenesHint: "（可不填）每个只会写一次，写过自动划掉",
  sceneHint: "写一个，回车加上",
  addScene: "加上",
  dropScene: (text) => `去掉「${text}」`,
  twice: "这个场景已经写过了，不用再加。",
  need: "填了梗概才能建",
  submit: "建好这张卡",
};

export const COMPOSER = {
  label: "给 AI 的话",
  placeholder: "输入想法或问题",
  send: "发送",
  stop: "停止回复",
  dropQuote: "去掉引用",
  wait: "AI 回复结束后可发送",
  over: (n) => `超出 ${n} 字，请删减后发送`,
  handoffNotes: "改完接着做",
  blockedByCard: "请先处理上方的待确认项",
  blockedByReply: "AI 正在回复",
  blockedByJob: "AI 正在处理其他任务",
  notes: (n) => `要交给 AI 的 ${n} 条`,
  notesTitle: "要交给 AI 的",
  notesCount: (n) => `${n} 条`,
  notesFoot: "点「只改这几条」，改完就停；点「改完接着做」，改完再往下做。刷新后不会丢失。",
  onlyNotes: (n) => `只改这 ${n} 条`,
  onlyNotesTip: "只按这几条意见修改，改完就停",
  dropNote: "删除这条",
};

function duration(seconds) {
  const s = Math.max(1, Math.round(seconds));
  return s < 60 ? `${s} 秒` : `${Math.round(s / 60)} 分钟`;
}

// 「刚刚 · 故事卡页」「昨天 · 线库」。session 是对话列表接口给的一行
export function sessionSub(session, now = new Date()) {
  const just = now - new Date(session.last_used) <= 5 * 60000;
  return [just ? SESSIONS.just : whenText(session.last_used, { now }), SESSIONS.pages[session.started_on.split(":")[0]]].filter(Boolean).join(" · ");
}

// 搜到的那句话：命中处前后各留几个字
export function snippet(text, query, around = 16) {
  const at = Math.max(0, text.toLowerCase().indexOf(query.toLowerCase()));
  const from = Math.max(0, at - around);
  const to = at + query.length + around * 2;
  return `${from ? "…" : ""}${text.slice(from, to)}${to < text.length ? "…" : ""}`;
}
