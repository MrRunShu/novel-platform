// 界面用词集中在这里：名称暂定，用户用过之后可能改，改名只动这个文件。画布上没有的字不要新加。
export const LABELS = {
  aiCreated: "✦ AI 创建",
  accept: "采纳这张卡",
  newCard: { title: "新建故事卡", name: "故事卡名", story: "故事梗概（可选）", create: "创建" },
  summarized: "更早的对话已压缩成摘要",
  unreadable: (n) => `对话记录里有 ${n} 行读不出，已经跳过，下面可能缺了几句。`,
  stopping: "正在停，这一步做完就停",
  tooManyNotes: (n, max) => `批注和补充说明一次最多带 ${max} 条（现在 ${n} 条），删掉几条再发`,
  startWrite: "开始写这张卡",
  edit: "修改",
  remove: "删除",
  // 聊天里的建议卡（画布上的字）
  suggest: {
    tag: "✦ AI 建议",
    accept: "采纳",
    reject: "拒绝",
    adopted: "✓ 已采纳",
    adoptedTag: "已采纳",
    rejectedTag: "已拒绝",
    undone: "已撤销",
    undo: "撤销",
    collapse: "收起",
    expand: "展开",
    chapterCount: (n) => `${n} 章`,
    cancel: "取消",
    askReason: "哪里不满意？可以不填",
    reasonHint: "比如：章数太多；终点不对",
    chapterNo: (n) => `第 ${n} 章`,
    endpoint: (text) => `终点：${text}`,
    reasonLabel: "拒绝这张建议卡", // 原因变成输入框上方的补充说明条时的标签
  },
  // 输入框上方的补充说明条（拒绝原因）：画布上写成"批注 · 标签：内容"
  noteChip: (label, text) => `批注 · ${label}：${text}`,
  removeNote: "去掉这条批注",
};

// 总览「写作」区域的书脊书架：新书不自带卷，零卷时的空状态
export const VOLUME_SHELF = {
  none: "还没有卷",
  addFirst: "新建第一卷",
  unnamed: "未命名的卷",
};

// 总览「故事卡」卡片：不属于任何卷的故事卡，和新建入口
export const LOOSE_CARDS = {
  title: "故事卡",
  add: "新故事卡",
  empty: "暂无不在卷内的故事卡。",
  untitled: "未命名",
  chapters: (n) => `${n} 章`,
};

// 线库（线库页、线库栏、总览"故事线"卡、写完后聊天里的一句话）。字取自画布 Lines / Volume / Write / Overview2
export const LINES = {
  library: "线库",
  card: "故事线",
  openSuffix: "条没完",
  cardAria: (n) => `故事线：${n} 条没完，进入线库`,
  none: "还没有线",
  pendingNote: (n) => `另有 ${n} 条待确认`,
  adopt: "采纳",
  reject: "拒绝",
  suggestLine: { adopted: "线已加入，并挂在这张卡上。", attached: "已挂到这张卡" },
  roleEdit: { label: "这条线的作用", holder: "这条线最终要到哪里（双击修改）" },
  chapterPending: {
    title: "待确认",
    hint: "这一章写完后 AI 提的，采不采纳由你定",
    kinds: { line: "新线候选", record: "线的记录", setting: "设定的变化" },
    // 这一章没有停在计划的章末时，它提的新线候选旁的提醒
    offEnd: "这章没有停在章末，候选可能来自越界内容",
    // 写完后更新失败（后端存在章上的 update_error）：不自动重试，作者点了才再做一次
    failed: "这一章的更新失败了：",
    retry: "重试",
    retrying: "重试中…",
  },
  proposed: (records, settings, lines) => `这张卡里我提了 ${records} 条线的记录、${settings} 处设定变化、${lines} 条新线候选，等你确认。去线库看 ›`,
  loading: "加载中…",
  closed: "已完结",
  remove: "删除",
  step: (p) => `${p.chapters ? `第 ${p.chapters[0]} 章` : "还没写成章"}：${[p.event, p.choice, p.result?.text].filter(Boolean).join("；")}`,
  seeds: "伏笔",
  noSeeds: "还没有伏笔",
  seed: (x) => `${x.text}（第 ${x.planted.no} 章埋下，${x.closed ? `第 ${x.closed.no} 章收了` : x.planned_close ? `计划第 ${x.planned_close.no} 章收` : "没收"}）`,
};

// 双击原地改的一格
export const IN_PLACE = { editTag: "正在修改 · 回车完成", editHint: "双击修改，点别处或按回车完成" };

export const VOLUME_PAGE = {
  premise: "本卷梗概",
  premiseHolder: "这一卷讲什么",
  nameHolder: "卷名（可以不填）",
  add: "新建",
  ending: "完结条件",
  endingHolder: "写到什么算完（双击写）",
  own: "自己写",
  answer: "就这样",
  leave: "你来定",
};

// 故事卡页
const CELL = { event: "变故", choice: "选择", result: "结果" };
export const CARD_PAGE = {
  loading: "加载中…",
  empty: "双击填写",
  outline: "故事卡纲",
  steps: "剧情",
  cells: CELL,
  addStep: "＋ 加一步",
  chapters: "章",
  no: (n) => `第 ${n} 章`,
  title: "章名",
  untitled: "未命名",
  story: "章纲",
  storyHolder: "这一章要讲什么？双击写",
  status: { planned: "待写", partial: "未写完", done: "已写完" },
  span: (steps) => (steps[0] === steps.at(-1) ? `第 ${steps[0]} 步` : `第 ${steps[0]}–${steps.at(-1)} 步`),
  outOfDate: "剧情已变，这一章跟不上",
  body: "正文",
  write: "写这一章",
  goOn: "接着写",
  rewrite: "重写",
  writeAll: "写完剩下的章",
  addChapter: "＋ 加一章",
  remove: "删除",
  removeAsk: "确定删除这一章吗？",
  removeText: "删除后无法恢复。",
  split: "分章",
  splitAgain: "重新分章",
  ask: "对分章的意见（可不填）",
  plan: "分章方案",
  planTitle: ({ kept, replaced, chapters }) => `分章方案：${replaced.length} 章换成 ${chapters.length} 章${kept.length ? `，${kept.length} 章不动` : ""}`,
  stale: "剧情或章又改过，这份方案不能用了，请重新分章。",
  reason: "哪里不合适（可不填）",
  accept: "采纳",
  reject: "不要",
  running: ({ label, detail }) => (detail.of ? `正在${label}，${detail.n} / ${detail.of} 章` : `正在${label}`),
  broken: ({ label, error }) => `${label}${error ? `没做完：${error}` : "已停止"}`,
  stop: "停止",
  resume: "接着做",
  dismiss: "知道了",
};

// 世界观页和总览上它的入口
export const WORLD = {
  title: "世界观设定",
  toc: "世界观目录",
  people: "人物",
  systems: "力量体系",
  count: ({ count, pending }) => (count ? `共 ${count} 条${pending ? `，${pending} 项待确认` : ""}` : "暂无设定"),
  name: "名称",
  one: "一句话介绍",
  rule: "小规则",
  addRule: "添加小规则",
  later: "以后的打算",
  spare: "备用",
  blank: "未填写",
  columns: { ability: "能力", state: "状态", resource: "资源" },
  relation: (name) => `与${name}`,
  becomes: (text) => `变为 ${text}`,
  add: "＋ 添加",
  remove: "删除",
  accept: "确认",
  reject: "忽略",
  removed: (name) => `删除「${name}」`,
  decided: { accept: (name) => `确认「${name}」`, reject: (name) => `忽略「${name}」` },
};

// 聊天顶上的对话列表（画布 Volume 右边聊天顶栏）
export const CHAT_SESSIONS = {
  menu: "这本书的对话",
  buttonTitle: (name) => `${name}（点开切换对话）`,
  newChat: "＋ 新对话",
  hint: "这本书的全部对话 · 在哪个页面都能接着聊",
  untitled: "新对话",
  rename: "改名",
  renameInput: "对话的名字",
  save: "保存",
  cancel: "取消",
  remove: "删除",
  removeAria: "删除这个对话",
  removeConfirm: "删掉这个对话的聊天记录？已经写进库里的东西不受影响。",
  createFailed: "没能新建对话，这句话还没发出去",
  search: "搜所有对话里说过的话",
  searchNone: "没有搜到",
  // 开场白：新建一个对话后聊天里的第一句（只在界面里显示，不存）
  openingChat: "这是一次新对话，上下文是干净的。",
  // 进还没有卷纲的整卷页时，聊天里放的一句：只在界面里显示，不进模型记忆
  openingVolume: "聊聊这一卷吧：主角想要什么、什么在拦着他、卷末走到哪，想到哪说到哪。",
  pages: { world: "世界观页", volume: "整卷页", card: "故事卡页" },
  just: "刚刚",
  today: "今天",
  yesterday: "昨天",
  at: (when, page) => `${when} · 在${page}`,
  skillRead: (names) => `查过：${names.join(" · ")}`,
  // 世界观页回复前的思考
  thinking: "正在想",
  replying: "正在回复",
  thought: (names) => (names.length ? `想过了 · 查过：${names.join(" · ")}` : "想过了"),
  thinkFailed: (reason) => `这次没想成：${reason}`,
  draftTitle: (title) => `起草稿：${title}`,
  draftFold: "收起",
  draftOpen: "展开全文",
  proposed: (points) => `已提出，待确认：${points.join("；")}`,
};

// 聊天里"已改"那一行的撤销和恢复；清单的写法和退回共用 REWIND
export const UNDO = {
  undone: "已撤销",
  undo: { go: "撤销", title: "撤销这次改动？", lost: "下列内容在这次改动之后又修改过，撤销后将被覆盖（可恢复）：", kept: "下列内容不会撤销：" },
  redo: { go: "恢复", title: "恢复这次改动？", lost: "下列内容在撤销之后又修改过，恢复后将被覆盖：", kept: "下列内容不会恢复：" },
};

// 聊天里的退回、分叉
export const REWIND = {
  rewind: "退回到这里",
  fork: "从这里分叉",
  forkSuffix: "（分叉）",
  askTitle: "退回到这一句之前？",
  askText: "这一句和之后的对话会收起，AI 在那之后写进书里的内容一起撤掉；你自己手改过的地方保留。另一个对话（分叉出来的，或分叉来源）里也还有的句子，它们改的内容不撤，退回后列给你看。这一句会放回输入框。",
  confirm: "退回",
  keptTitle: "有几处没有退",
  keptText: "别的改动都撤掉了，下面这些保留现在的样子：",
  ok: "知道了",
  line: (label, name, column, reason) => `${label}${name ? `「${name}」` : ""}${column ? `的${column}` : ""}：${reason}`,
  by: (reason, name) => `${reason}（${name}）`,
  times: (line, n) => `${line}（${n} 处）`,
  otherColumn: "一项内容",
  columns: {
    正文: "正文", title: "标题", name: "名字", body: "内容", content: "内容", text: "内容", outline: "卷纲", tone: "基调", idea: "想法",
    status: "状态", state: "采纳状态", intro: "介绍", tags: "标签", role: "作用", note: "说明", what: "埋了什么", plan_close: "打算在哪收",
    who: "谁", place: "地点", goal: "目标", conflict: "冲突", outcome: "结果", plant: "埋下的东西", why: "理由", value: "值", item: "项目",
    end_state: "停在哪", endpoint: "终点", line_id: "挂的线", line_ids: "涉及的线",
    card_id: "所在故事卡", chapter_id: "所在章", abilities: "力量体系",
    happened: "发生在", links: "关联", later: "以后的打算", spare: "备用", hinders: "会不会拦住主角", tier: "档位", main: "主要归属", others: "其他归属",
    manner: "办事方式", identity: "身份和经历", stance: "立场", last_resort: "底牌", secret: "秘密", power: "力量体系里的哪一项", delta: "增减的数量",
    words: "原话", rule: "整理成的规则", edge: "规则的边界", candidates: "候选", halves: "说了一半的话", by: "谁填的", choice: "选中的",
    asked: "问过几次", left_to_ai: "是不是交给 AI", mode: "怎么问", paused: "停着没有", pending: "正在问的问题",
    position: "从哪一步开始", event: "变故", choice_why: "为什么这么选", options: "没选的选项", done: "办成没有", result: "结果", situation: "新情况",
    situation_good: "新情况有利还是不利", natural: "自然后果的理由", natural_ok: "就这样", event_short: "变故的短句", choice_by: "谁选的",
    premise: "梗概", lead_in: "中间的事", lead_in_ask: "中间的事怎么办", est_chapters: "预计章数", stage_id: "所在阶段", story: "章纲",
    suggestion: "建议", quote: "原句", about: "牵涉的东西", shape: "走势", plan: "这一卷兑现还是留给后面", paid_card_id: "在哪张故事卡兑现",
  },
};

// 看 AI 每次发给模型什么、拿回什么
export const REQUESTS = {
  look: "看发给模型的内容",
  allJobs: "AI 干过的活",
  title: "发给模型的内容",
  close: "关闭",
  back: "‹ 回到清单",
  loading: "读取中…",
  none: "还没有调用模型的记录",
  noOwn: "这一条没有自己单独的调用记录，下面是这个对话里的全部调用。",
  reply: "聊天回复",
  failed: "这次调用出错了",
  usage: { tokens_in: "输入", tokens_out: "输出", tokens_cache: "缓存", tokens_think: "思考" },
  system: "系统提示词",
  messages: (n) => `发给模型的消息（${n} 条）`,
  tools: (n) => `带了哪些工具（${n} 个）`,
  noTools: "这次没带工具",
  params: "参数",
  answer: "模型回复",
  thinking: "思考",
  calls: "要调用的工具",
  results: "工具返回",
  empty: "（没有文字）",
  me: "你",
  ai: "AI",
  types: { human: "发给模型的话", ai: "AI 之前说的", tool: "工具返回", system: "系统" },
};

// 正文页；没写完的卡那一行和导出的 txt 一致（storage/booktext.py）
export const BOOK = {
  title: "正文",
  entry: "从头读到尾，导出 txt",
  back: "‹ 总览",
  export: "导出 txt",
  toc: "目录",
  chapter: (n, title) => `第 ${n} 章 ${title}`.trim(),
  gap: (title, left) => `故事卡「${title}」${left ? `还有 ${left} 章未写完` : "未写"}`,
  empty: "暂无已写章节",
};

// 设置页和输入框旁的模型菜单
export const SETTINGS = {
  title: "设置",
  open: "前往设置 ›",
  providers: "服务商",
  key: "API 密钥",
  keyPlaceholder: "请输入 API 密钥",
  keyFilled: (tail) => (tail ? `•••• •••• ${tail}` : "已填写"),
  url: "API 地址",
  verify: "验证并保存",
  verifying: "验证中…",
  connected: "已连接",
  remove: "移除",
  removeTitle: (name) => `移除 ${name}？`,
  removeAsk: (name) => `移除后将无法使用 ${name} 的模型，已写好的内容不受影响。`,
  needPackage: (name) => `需要安装 ${name}，安装后才能连接。`,
  modelName: "模型名称，需与服务商文档一致",
  context: "上下文长度，选填",
  addModel: "添加",
  noList: "该地址没有提供模型列表，无法验证密钥，也可能是地址不对。请手动添加模型名称。",
  defaultModel: "默认模型",
  noModel: "未连接模型",
  foot: "API 密钥仅保存在本机。费用由服务商收取。",
};
