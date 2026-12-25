// 界面用词集中在这里：名称暂定，用户用过之后可能改，改名只动这个文件。画布上没有的字不要新加。
export const LABELS = {
  aiCreated: "✦ AI 创建",
  accept: "采纳这张卡",
  newCard: { title: "新建故事卡", name: "故事卡名", story: "故事梗概（可选）", create: "创建" },
  planning: "AI 正在规划章节", // 规划章表要等几十秒
  planRetry: (n) => `规划没通过检查，正在重新规划（第 ${n} 次）`, // 规划被校验打回重问时，替换上一句
  summarized: "更早的对话已压缩成摘要",
  unreadable: (n) => `对话记录里有 ${n} 行读不出，已经跳过，下面可能缺了几句。`,
  stopping: "正在停，这一步做完就停",
  tooManyNotes: (n, max) => `批注和补充说明一次最多带 ${max} 条（现在 ${n} 条），删掉几条再发`,
  // 章表每章的"这章有什么戏"（画布 Write 第 2 页）
  scenes: {
    label: "这章有什么戏",
    add: "＋ 加一种戏",
    menu: "从开关名单里选",
    remove: (name) => `去掉「${name}」`,
    auto: (name) => `程序自己判断的，不用勾：${name}`,
    skills: "会加载的技巧",
    found: "按这一章的内容检索到的技巧",
    noSkills: "这一章没有找到合适的技巧",
  },
  // 写章压缩
  compress: {
    running: "正文超过 3000 字，正在压缩…",
    over: "这一章压缩后仍超过 3000 字，请手动删减",
  },
  startWrite: "开始写这张卡",
  edit: "修改",
  remove: "删除",
  story: "故事介绍",
  aiWhy: "AI 为什么这样写",
  createdOn: (date) => `创建于 ${date.slice(5)}`,
  // 卡页概况里的章数：已写 = 写完的章；写到一半的另说（有才说）；没全写完才说计划几章；一章也没有就不说
  chapterCount: ({ total, done, partial }) => {
    if (!total) return "";
    return [done && `已写 ${done} 章`, partial && `写到一半 ${partial} 章`, done < total && `计划 ${total} 章`].filter(Boolean).join(" · ");
  },
  // 聚焦页（卡的章表）：字取自画布；"章末""这一章看得到／看不到（没发给它）"是设计线暂定的名字，用户用过后可能改
  focus: {
    title: "章节安排",
    exit: "退出聚焦模式",
    endpoint: "终点",
    people: "人物状态变化",
    check: "检测",
    task: "本章功能",
    end: "章末",
    plannedEnd: "计划章末",
    actual: "实际",
    details: "展开这一章的细节",
    sees: "这一章看得到",
    chapterPeople: "涉及的人物",
    unseen: "看不到（没发给它）",
    pack: "看看写章组件（发给写章模型的）",
    packSent: "开写时真发给模型的",
    packWillSend: "写的时候将要发给模型的",
    aiTouched: "✦ AI 刚改",
    write: "写这一章",
    remove: "删除这一章",
    reached: "✓ 达成",
    off: "⚠ 偏离",
    // 章页正文上方的横幅：这一章写完后检测发现没有停在计划的章末（"没写到"和"写越过"检测里分不开，所以用词中性）
    offEndBanner: "这一章没有停在计划的章末",
    overstep: (names) => `可能越界：${names}`,
    // 检测汇总行："N 章达成、M 章偏离"，有不发清单命中时另说一句条数
    tally: (reached, off) => [reached && `${reached} 章达成`, off && `${off} 章偏离`].filter(Boolean).join("、"),
    oversteps: (n) => `可能越界 ${n} 条`,
    deleteLast: "删除后，最后一章的章末就是卡的终点。",
    // 展开细节里的"本章伏笔"
    seeds: "本章伏笔",
    seedsNone: "这一章没有伏笔",
    plant: (what, to) => `埋：${what}${to ? ` → 打算收：${to}` : ""}`,
    close: (what, at) => `收：${what}${at ? `（${at}埋的）` : ""}`,
    removeSeed: (what) => `去掉「${what}」`,
    addPlant: "＋ 埋一笔",
    addClose: "＋ 收一笔",
    plantWhat: "埋了什么",
    plantTo: "打算在哪收（选填）",
    plantOk: "加上",
    plantCancel: "取消",
    closePick: "收哪一笔",
    closeNone: "没有可收的伏笔",
    closeMenu: "从没收的伏笔里选",
    // 张力分：1 最松，5 最紧；0 是没填
    tension: "张力",
    tensionNone: "—",
    tensionMenu: "选张力分",
    tensionNotes: ["平静", "有暗流、不安", "有明显冲突或危险", "危机、局势变坏", "高潮"],
    tensionTitle: (score) => (score ? `张力 ${score} 分：点这里改` : "还没打张力分：点这里选"),
    curve: { label: "张力", aria: "每章的张力分", point: (position, score) => `第 ${position} 章 · ${score} 分` },
  },
  // 聚焦页脚
  foot: {
    pending: "这张卡就这样？",
    accepted: "已采纳。可以开始写了",
    writeFirst: (n) => `写第 ${n} 章`,
    allDone: (words) => `这张卡写完了 · 共约 ${words} 字`,
  },
  // 聊天里的建议卡（画布上的字）；replanned 是已有的卡被重新规划时代替一句话写的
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
    replanned: "重新规划了这张卡的章",
    reasonLabel: "拒绝这张建议卡", // 原因变成输入框上方的补充说明条时的标签
  },
  // 连续写章（"交给 AI"在卡页上的单一动作）和单章写章在聊天里的状态；字取自画布
  run: {
    live: "写作中",
    stop: "停止",
    result: "看看结果",
    wrote: "已写",
    // 一章的名字：第 N 章 · 标题（没有标题就只有章号）
    chapter: (n, title) => `第 ${n} 章${title ? ` · ${title}` : ""}`,
    writing: (what) => `正在写：${what}`,
    progress: (at, total, wrote) => `第 ${at} / ${total} 章 · 已写 ${wrote} 章`,
    done: (n) => `写完了，${n} 章`,
    doneSub: (words, reached) => `共约 ${words} 字${reached ? "，终点已到达" : ""}`,
    stopped: "已停止",
    stoppedSub: (n) => `已写 ${n} 章，可以接着写`,
    // "交给 AI"要连续写章时先问一句。total 是章总数，left 是还没写完的章数（含写到一半的），position 是从第几章开始，resume 为真是第一章写到一半
    askWrite: {
      title: ({ position, resume, total, left }) =>
        resume
          ? `要接着写第 ${position} 章，并连续写完剩下的 ${left} 章吗？`
          : left === total
            ? `要让 AI 连续写完这张卡的 ${total} 章吗？`
            : `要让 AI 接着写这张卡剩下的 ${left} 章吗？`,
      message: ({ position, adopt }) =>
        `会从第 ${position} 章开始，一章接一章写下去，直到写完或你点停止。写章会用掉一次生成。${adopt ? "这张卡也会被采纳。" : ""}`,
      confirm: "开始写",
    },
    rewriteDone: (n) => `重写完了，${n} 章`,
    rewriteStoppedSub: (n) => `已重写 ${n} 章，没重写的批注还留着`,
    allDone: "这张卡的章都写完了，想改哪里点聚焦模式，或在聊天里告诉我。",
    prepareSteps: ["读本章任务", "拼写章组件", "回顾前文摘要"], // 准备阶段页面自己一条条演的清单
    interrupted: "生成中断，可从中断处继续。", // 上次软件关掉时这一章没写完
  },
  // 聚焦页的批注（画布上的字）：每处的名字、批注框、标记
  anno: {
    applying: "AI 正在按批注修改……", // 聊天里"发送给 AI"之后的等待行
    entry: "批注",
    hint: "点本章功能、章末或终点旁边的“批注”，可以批注",
    title: (label) => `对「${label}」说点什么`,
    placeholder: "想怎么改这个？比如：再慢一点、这里不要写陷阱",
    send: "发送给 AI",
    keep: "保存",
    draft: "批注待发送",
    draftTip: "点一下继续编辑",
    discard: "删除这条批注",
    sent: "批注已发送",
    applied: "已改",
    where: {
      head: "终点和人物状态变化",
      task: (n) => `第 ${n} 章 · 本章功能`,
      end: (n, last) => (last ? "终点" : `第 ${n} 章 · 章末`),
      body: (n) => `第 ${n} 章 · 这一章`,
    },
    // 聊天里发出去的批注那一行
    line: (label, text) => `批注 · ${label}：${text}`,
    // 标题放不下太多章号（弹窗标题不折行）：4 章起只写章数，章号挪到内容第一句
    rewrite: {
      title: (positions) => (positions.length > 3 ? `要让 AI 按批注重写 ${positions.length} 章吗？` : `要让 AI 按批注重写第 ${positions.join("、")} 章吗？`),
      message: (positions) =>
        (positions.length > 3 ? `要重写的是第 ${positions.join("、")} 章。` : "") +
        (positions.length > 1 ? "会一章接一章重写，每章用掉一次生成；" : "只重写这一章，用掉一次生成；") +
        `重写会替换${positions.length > 1 ? "这几章" : "这一章"}现在的正文，别的章不动（写的过程中点停止，或在这一章页里丢弃，可以还原）。`,
      confirm: "开始重写",
    },
    busyKeep: "现在正在写，批注先留着，写完再点“发送给 AI”或“交给 AI”",
    chapterGone: "要重写的章已经不在了，这些批注已去掉",
  },
  // 聊天里的问题卡：卡上"规划时必须知道、又没法补"的问题；和控制台"待回答"页签是同一份回答
  qcard: {
    title: "AI 想先问你几个问题",
    answered: "已回答",
    unsaved: "未保存",
    no: (i, n) => `问题 ${i} / ${n}`,
    prev: "上一题",
    skip: "跳过",
    next: "下一题",
    holder: "写下你的回答",
    aria: (q) => `回答：${q}`,
    save: "保存",
    replan: "按回答重新规划",
    busy: "AI 正在规划…",
    busyRetry: (n) => LABELS.planRetry(n),
  },
  // 章页正文里线的标记（画布 Write）：图例、点一下的小框、改范围；位置对不上的那句是施工线暂定的
  marks: {
    legend: "线的标记，点一下看",
    popup: "这一段属于哪条线",
    title: (lineName) => lineName,
    quote: (text) => `「${text}」`,
    range: "改范围",
    goLine: "去线库看 ›",
    hint: "用鼠标选中新的范围",
    cancel: "取消",
    rangeOk: "改成这一段",
    stale: (n) => `有 ${n} 条标记位置对不上了，去线库看`,
    // 选中文字自己标成线
    pick: {
      title: "把这段标成线",
      line: "属于哪条线",
      note: "一句说明（选填）",
      ok: "标上",
      loading: "正在读线…",
      noLines: "这本书还没有线，先到线库里建一条",
      short: (n, min) => `至少 ${min} 个字，现在只选了 ${n} 个`,
      long: (n, max) => `最多 ${max} 个字，现在选了 ${n} 个`,
      duplicate: (line) => `这一段已经标在「${line}」上了`,
    },
    remove: "删掉标记",
    removeAsk: { title: "删掉这个标记吗？", message: "会同时删掉线库里这条记录。", shared: (line) => `这条记录还在别的线上，只会从「${line}」里拿掉。`, ok: "删掉" },
  },
  // 输入框上方的补充说明条（拒绝原因、批注）：画布上写成"批注 · 标签：内容"
  noteChip: (label, text) => `批注 · ${label}：${text}`,
  removeNote: "去掉这条批注",
  composerBusy: "等 AI 处理完再说", // AI 在忙时输入框的占位字（"AI 正在……"这一行在聊天里画）
  // AI 创建的卡第一次进卡页时，聊天里说的一句话；没有章的说采纳后怎么规划，带章的说怎么写
  cardOpening: (name, hasChapters) =>
    !hasChapters
      ? `这是我为你建议的一张卡：《${name}》。觉得合适就点“采纳”，再点“让 AI 规划章节”。`
      : `这是我为你建议的一张卡：《${name}》。故事介绍和每章写什么我都想好了，你可以直接改，也可以点第 1 章右边的“写这一章”，我马上开始写。想逐章细看、逐条批注，点上面卡片右上角的“聚焦模式”。`,
};

// 总览「写作」区域的书脊书架：新书不自带卷，零卷时的空状态
export const VOLUME_SHELF = {
  none: "还没有卷",
  addFirst: "新建第一卷",
  addFirstMessage: "会新增第一卷。", // 新增一卷前的确认说明，零卷时
  addMessage: "会新增一卷，排在最后。",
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
const clip = (text, n = 16) => (text.length > n ? `${text.slice(0, n)}…` : text);
export const LINES = {
  library: "线库",
  line: "线",
  card: "故事线",
  openSuffix: "条没完",
  cardAria: (n) => `故事线：${n} 条没完，进入线库`,
  none: "还没有线",
  pendingNote: (n) => `另有 ${n} 条待确认`,
  summary: (total, open, closed) => `共 ${total} 条 · 没完 ${open} 条 · 已收 ${closed} 条 · 双击一条线展开`,
  search: "搜索线名或相关人物",
  searchShort: "搜索线名或人物",
  openTitle: "没完的线",
  closedTitle: "已收的线",
  count: (n) => `${n} 条`,
  people: (names) => `相关人物：${names || "—"}`,
  records: (n) => `${n} 条记录`,
  // 线库、伏笔里的章号是全书章号，写明"全书"，和卡页上卡里的"第 N 章"分开
  bookChapter: (n) => `全书第 ${n} 章`,
  // 最近一条记录在哪：有章号写章号，没有就写卡名
  recent: (place) => `最近 · ${place.chapter_no ? LINES.bookChapter(place.chapter_no) : place.card_name}`,
  // 记录的位置：挂卡不挂章的记录 chapter_no 是 0，不写章，写到卡
  recordMeta: (r) => (r.chapter_no ? LINES.bookChapter(r.chapter_no) : r.card_name),
  // 节点的两个属性（埋下了什么、收了什么）写在记录下面，一项一行；都没有是空数组。item 带 plants、closes_seed、closes_line
  marksOf: (item) => [
    ...(item.plants ?? []).map((p) => LINES.planted(p.what)),
    ...(item.closes_seed ? [LINES.closedSeed(item.closes_seed.what)] : []),
    ...(item.closes_line ? [LINES.closedLine] : []),
  ],
  planted: (what) => `埋下：${what}`,
  closedSeed: (what) => `收了伏笔「${clip(what)}」`,
  closedLine: "收了这条线",
  // 记录下面一行：和另一条线的关系；relation 为空只是同时属于
  relationText: { "": "同时属于", clash: "在这里和它相撞：", merge: "在这里汇流：" },
  noOpenMatch: (q) => `没有和「${q}」有关的没完的线。`,
  noMatch: (q) => `没有和「${q}」有关的线。`,
  add: "新增一条线",
  addName: "线名",
  addRole: "作用：这条线最终要到哪里",
  candidate: "新线候选",
  aiProposed: "AI 提的，等你确认",
  adopt: "采纳",
  reject: "拒绝",
  quote: "引用",
  back: "返回线库",
  backToVolume: "回到正文创作",
  backToCard: "回到故事卡的章",
  join: "加入",
  joined: "已加入",
  joinAria: (name, on) => `${on ? "从这一卷去掉" : "加入这一卷"}${name}`,
  joinCardAria: (name, on) => `${on ? "从这张卡取下" : "挂到这张卡"}${name}`,
  stat: (open, records, plants, closes) => `${open ? "没完" : "已收"} · ${records} 条记录 · 埋下 ${plants} 笔 · 收了 ${closes} 笔`,
  openedBy: "开启",
  openedByPre: "由",
  loading: "加载中…",
  openRow: (name) => `${name}，双击展开`,
  addOk: "新增",
  removeOk: "删除",
  dropAsk: "确定删掉这条记录吗？",
  dropBody: "正文不动，只是这条记录从线上拿掉。",
  noVolume: "不在卷内", // 记录、伏笔所在的卡不属于任何卷
  unnamedVolume: "未命名的卷",
  pendingTip: "待确认",
  role: "作用",
  editName: "改线名",
  editRole: "改作用",
  more: "更多：合并、删除",
  merge: "合并到另一条线",
  mergeHint: "两条线写的是同一件事时用",
  remove: "删除这条线",
  removeHint: "删前会再确认",
  removeAsk: "确定删除这条线吗？",
  removeBody: "这条线和只属于它的记录会一起删掉，正文不动。",
  axis: "轨迹",
  axisHint: "鼠标移到点上看是哪一章；点一个点，下面那条记录会高亮；双击也可以切换列表和竖线",
  recordsTitle: "记录",
  recSummary: (n, pending) => `${n} 条${pending ? ` · ${pending} 条待确认` : ""}`,
  view: "记录的显示方式",
  viewList: "列表",
  viewLine: "竖线",
  gap: (n) => `隔了 ${n} 章`,
  goChapter: "去那一章 ›",
  recMore: "这条记录的更多操作",
  relation: "线的关系",
  edit: "编辑",
  clashMenu: "相撞…",
  flow: "汇流…",
  spawn: "开启新线…",
  setMarks: "埋下／收了…",
  move: "移到别的线",
  drop: "删掉",
  opened: "开启了",
  chapterGone: "章已删",
  pick: {
    clash: { title: "相撞：这一处和哪条线撞上了？", ask: "两条线在这里碰一次，碰完各走各的，都还活着。这条记录会同时出现在两条线上。", ok: "确定" },
    join: { title: "汇流：这一处和哪条线合成一条？", ask: "两条线在这里合成一条，另一条以后没有下文。这条记录会同时出现在两条线上。", ok: "确定" },
    spawn: { title: "开启新线：这一处开启了哪条线？", ask: "这条线做到这里有了结果，由此开启另一条线。新建一条，或选已有的线；那条线从这一处开始。", ok: "确定" },
    merge: { title: (name) => `合并：把「${name}」合并到哪条线？`, ask: (name) => `两条线写的是同一件事时用。记录全部移过去，按章号排好，「${name}」从线库里消失。`, ok: "合并" },
    move: { title: "移到别的线", ask: "这条记录改放到另一条线上，埋下、收了什么都跟着它。", ok: "确定" },
    newLine: "新建一条线",
    newName: "新线的名字",
    newRole: "作用：这条线最终要到哪里",
    mergePreview: (name, n) => `合并后，「${name}」共 ${n} 条记录；作用保留「${name}」的。`,
    cancel: "取消",
  },
  // 卡页聊天里 propose_lines 提的新线（建议卡）、卡页控制台"故事线"里的新线候选、章页下方的待确认条
  suggestLine: { adopted: "线已加入，并挂在这张卡上。要重新规划才会用上它。", replan: "去重新规划", attached: "已挂到这张卡" },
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
  chapterLines: { title: "涉及的线", pending: "待确认", closesLine: "收线" },
  // 线的三种标签、"几章没出现"提醒（画布 Lines）
  tags: { main: "主线", long: "长线", reference: "参照线" },
  absent: (n) => `已经 ${n} 章没出现`,
  // 线库的两种看法：存在地址的 ?view= 上
  views: { aria: "线库的看法", list: "列表", seed: "伏笔" },
  // 伏笔视图（画布 Lines 视图三）：只读
  seeds: {
    aria: "伏笔",
    hint: "全书所有伏笔，一行一笔。和线是同一份数据，这里换一种看法；伏笔可以不挂在任何线上。",
    volume: "卷",
    status: "收了没",
    all: "全部",
    open: "没收",
    closed: "已收",
    planned: "计划中",
    noVolume: "不在卷内",
    total: (n) => `共 ${n} 笔`,
    cols: { what: "埋了什么", at: "埋在", closeAt: "打算在哪收", line: "挂在哪条线", state: "收了没" },
    undecided: "（还没定）",
    noLine: "不挂线",
    goLine: "去线里看 ›",
    goLineAria: (what) => `去线里看「${what}」`,
    none: "没有符合筛选的伏笔。",
    empty: "还没有伏笔。",
  },
  // 展开一条线里"线的属性"几行
  props: {
    flags: "线的类型",
    main: "主线",
    mainTip: "全书只有一条主线；设成主线，别的线就不是了",
    long: "长线",
    longTip: "跨度很长的线，不提醒「几章没出现」",
    reference: "参照线",
    referenceTip: "不写进正文，只给规划看",
    referenceNote: "参照线 · 节点按真实发生的时间排，只给规划看；写章只看到这一章该露出来的那一点。",
    impact: "怎么影响主线",
    impactHolder: "这条线怎么影响主线（点这里写）",
    clash: "会和哪条线相撞",
    clashHolder: "大概和哪条线、在哪里相撞（点这里写）",
    people: "涉及人物和关系怎么变",
    peopleHolder: "涉及哪些人物、他们的关系怎么变（点这里写）",
  },
  // 节点的两个属性（NodeMarks：章页选字标线、记录的「埋下／收了…」共用）
  nodeMarks: {
    title: "埋下／收了什么",
    plants: "埋下了什么（选填）",
    plantHolder: "埋下的一件没解决的事，一句话",
    addPlant: "＋ 加一笔",
    removePlant: (n) => `去掉第 ${n} 笔`,
    ok: "保存",
  },
  closes: {
    label: "收了什么",
    noClose: "不收",
    line: "这条线",
    seed: "一笔伏笔",
    pick: "选一笔没收的伏笔",
    loading: "正在读伏笔…",
    none: "还没有可收的伏笔（要先埋下）",
    at: (label) => (label ? `埋在 ${label}` : "埋的位置未定"),
  },
  proposed: (records, settings, lines) => `这张卡里我提了 ${records} 条线的记录、${settings} 处设定变化、${lines} 条新线候选，等你确认。去线库看 ›`,
};

// 卡的"让 AI 规划章节"：没有章时是首次规划，有章（都是待写章）时是重新规划，同一个组件
export const PLAN_AI = {
  emptyText: "这张卡还没有章。",
  emptyHint: "让 AI 按卡纲规划章节，或自己点“＋ 加一章”一章一章写。",
  replanText: "想换个排法？写下意见，AI 会连同你回答过的问题一起重排。结果先当建议等你采纳，不要就拒绝，会还原成现在这样。",
  opinion: "你的意见（可不填）",
  opinionHolder: "例：第二章先让他遇到师兄，别直接见师父",
  plan: "让 AI 规划章节",
  replan: "按我的回答和意见重新规划",
  replanOpen: "对章表不满意？重新规划…",
  busy: "AI 正在规划…",
  busyRetry: (n) => LABELS.planRetry(n),
};

// 写章时"对这一章的要求"的收起入口（重写、接着写）
export const WRITE_IDEA = {
  fold: "对这一章有要求？",
  holder: "例：这次让主角更克制一点",
  close: "收起，不带要求",
};

// 卡纲、卷纲的控制台（画布 Write / Volume）：同一个组件，胶囊由这里的表决定；warn 的数字用淡金色（要用户动手）
export const CONSOLE = {
  editTag: "正在修改 · 回车完成",
  editHint: "双击修改，点别处或按回车完成",
  focus: "聚焦模式",
  focusTip: "逐章细看、直接改章表",
  quote: "引用",
  mineSave: "保存",
  mineUnsent: "想法未发送",
  mineSend: "发送给 AI",
  mineSendTip: "把这段话当作你在聊天里说的一句话，连同还没发的批注一起发给 AI",
  mineHeld: (n) => `还有 ${n} 条“重写本章”的批注没发，在聊天里点“交给 AI”`,
  answerOk: "答好了",
  answered: "已回答",
  reopen: "改",
  answerHolder: "写下你的回答",
  answerAria: (q) => `回答：${q}`,
  reopenAria: (q) => `修改对“${q}”的回答`,
  noQuestions: "没有要回答的",
  noLineYet: "还没有挂线",
  noLineVolume: "还没有",
  noPeopleYet: "写完章后会自动列出出场的人物，也可以点“＋ 加人物”自己加。",
  addPerson: "＋ 加人物",
  dropPersonTip: (name) => `点一下取下${name}`,
  chapterLineTip: "这张卡章计划里涉及的线，只读；要改去章表",
  // 控制台"伏笔 N"：全书没收的伏笔，标出哪些计划在这张卡收
  seedsNone: "全书没有没收的伏笔",
  seedAt: (label) => (label ? `埋在 ${label}` : "埋的位置未定"),
  seedAi: "AI 提议这张卡收",
  seedNotHere: "不在这张卡收",
  seedsNote: "规划这张卡时，AI 拿到的是这份清单，自己提议收哪几笔；什么时候到下一个大转折由卷纲给建议。",
  chaptersLoading: "正在读各章计划…",
  fromChapters: (positions) => `来自第 ${[...positions].sort((a, b) => a - b).join("、")} 章`,
  // 选人弹层（PersonPicker）
  picker: {
    title: "加人物",
    search: "搜名字或标签",
    planned: "计划里提到的",
    none: "没有别的人物了",
    noMatch: "没有匹配的人物",
    noFaction: "无归属",
    more: (n) => `还有 ${n} 个`,
  },
  endpoint: "终点",
  endpointAria: "这张卡的终点",
  endpointHolder: "这张卡最后停在哪里？双击写",
  coreAria: "这张卡讲什么故事",
  coreHolder: "这张卡讲什么故事？双击写",
  toneAria: "这一卷的基调",
  toneHolder: "这一卷的基调？双击写",
  mineEmpty: { card: "点这里写下你对这张卡的想法", volume: "点这里写下你对这一卷的想法" },
  mineHolder: { card: "对这张卡有什么想法，随时写在这里", volume: "对这一卷有什么想法，随时写在这里" },
  mineAria: "我的想法",
  mineEdit: "修改我的想法",
  mineTip: "点一下修改",
  removeLine: (name) => `取下${name}`,
  quoteLine: (name) => `引用${name}`,
  planShifts: "人物状态变化",
  planResources: "资源变化",
  planStory: "故事介绍",
  planNone: "这张卡里没有",
  planStale: (names) => `设定已变：${names.join("、")}在规划之后改过。`,
  planStaleGo: "重新规划",
  // 和"设定已变"同一行：规划之后作者改过规划的输入（回答、挂的线、想法、人物、卡纲）
  planInputsChanged: "输入改过，规划还没更新，可以重新规划。",
  planStoryNone: "还没有故事介绍",
  resourceText: (person, resource, kind, note, chapter) => `${person}：${kind}「${resource}」${chapter ? `（第 ${chapter} 章）` : ""}${note ? ` ${note}` : ""}`,
  shiftText: (name, before, after, chapter) => `${name}：${before || "（无）"} → ${after || "（无）"}${chapter ? `（第 ${chapter} 章）` : ""}`,
  // 两种控制台各自的字：kicker 是框顶的小标题；caps 的 id 对应 Console.js 里的 PANELS
  card: {
    openText: "展开故事卡纲",
    kicker: "故事卡纲　这张卡要讲什么故事",
    addLine: "＋ 挂一条线",
    caps: [
      { id: "mine", label: "我的想法", hint: "我的想法　随时写，规划时原样交给 AI" },
      { id: "lines", label: "故事线", hint: "涉及的线　点“＋ 挂一条线”，到线库里选" },
      { id: "people", label: "人物", hint: "对应的人物　点名字取下，点“＋ 加人物”加上" },
      { id: "questions", label: "待回答", hint: "缺信息的问题　规划时必须知道、又没法补的" },
      { id: "seeds", label: "伏笔", hint: "没收的伏笔　已经埋下、还没收的" },
      { id: "plan", label: "AI 的规划", hint: "AI 的规划　人物状态变化、资源变化、故事介绍" },
    ],
  },
  volume: {
    openText: "展开卷纲",
    kicker: "卷纲　这一卷的基调",
    addLine: "＋ 加一条线",
    caps: [
      { id: "mine", label: "我的想法", hint: "我的想法　随时写，规划时原样交给 AI" },
      { id: "lines", label: "涉及的线", hint: "这一卷涉及的线　点“＋ 加一条线”，到线库里选" },
      { id: "questions", label: "待回答", hint: "缺信息的问题　规划时必须知道、又没法补的" },
    ],
  },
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
    task: "本章任务", end_state: "章末情形", endpoint: "终点", needs: "需要的设定", line_id: "挂的线", line_ids: "涉及的线", lines: "挂的线",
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
