// 演示页的数据，全是写死的。形状就是聊天栏要后端给的形状（见施工记录里的清单）；故事内容取自画布的示例。
export const CARD_NAME = "欠债三亿的冒险者";
const step = (n) => ("step:s" + n);
const LONG = "这一段特别长，用来看文字很多的时候会不会撑破格子：和真带着三个队友一路从阿克塞尔走到王都，途中欠下的钱越滚越多，".repeat(4);

const started = { id: "r1", kind: "done", mark: "yes", text: `开始了 · 推演「${CARD_NAME}」`, details: [{ label: "推到哪", text: "这张卡的终点" }, { label: "节奏", text: "轻松" }, { label: "不受影响", text: "世界观、已经写好的章" }] };
const picked = { id: "r2", kind: "done", mark: "yes", text: "第 3 步", answer: "招队友", link: step(3), details: [{ label: "问题", text: "阿克娅被蟾蜍吞了，两个人打不过。和真怎么办？" }, { label: "选了", text: "招队友：接下来会有新人进队" }] };
const said = { id: "r3", kind: "author", text: "队友可以很强，但得有毛病，不然太顺了。", can: ["rewind", "fork", "request"] };
const heard = { id: "r4", kind: "ai", text: "看到了。来应征的惠惠是上级职业，但只会一招，放完就倒。" };
const ruled = { id: "r5", kind: "done", mark: "yes", text: "已采纳 · 死亡宣告", link: step(11), change_id: "g1", details: [{ label: "内容", text: "魔王军干部能对人宣告死亡。" }] };
const pushReport = {
  id: "r6", kind: "report", title: "推演完成，共 15 步", change_id: "g1", next: { text: "有 9 项新内容待确认", link: "card:k1" },
  sections: [
    { kind: "changed", rows: [{ text: "剧情路线图多了 15 步", link: "card:k1" }, { text: "采用了你的 1 处选择", link: step(3) }, { text: "你的补充已用于第 4 步", link: step(4) }] },
    { kind: "kept", rows: [{ text: "世界观没动" }, { text: "暂无已写章节" }] },
  ],
};

export const question = {
  id: "q3", type: "question", title: "第 3 步：阿克娅被蟾蜍吞了，两个人打不过。和真怎么办？", free_text: true, skippable: true, link: step(3),
  options: [{ key: "a", text: "招队友", effect: "接下来会有新人进队" }, { key: "b", text: "一个人逃回镇上", effect: "这趟白跑，还是没钱" }, { key: "c", text: "拿阿克娅当诱饵", effect: "蟾蜍打得掉，阿克娅会记仇" }],
};
export const rule = {
  id: "rule", type: "proposal", label: "新规则", title: "死亡宣告", work: true, link: step(11),
  details: [{ key: "what", text: "魔王军干部能对人宣告死亡，被宣告的人一周后死去。" }, { key: "why", text: "惠惠天天轰古城，干部贝尔迪亚上门报复，对达克妮丝下了手。" }, { key: "adopted", text: "和真得在一周内想出办法。" }, { key: "ignored", text: "更换变故，重想第 11 步。" }],
};
const item = (id, name, text, n) => ({ id, name, text, link: step(n) });
export const batch = {
  id: "batch", type: "batch", title: "有 9 项新内容待确认",
  groups: [
    { kind: "setting", items: [item("n1", "爆裂魔法", "一天只能放一发，放完就倒", 4), item("n2", "窃盗", "随机偷走对方身上的一样东西", 6), item("n3", "飞行高丽菜", "会飞的高丽菜，抓到能卖钱", 7)] },
    { kind: "person", items: [item("n4", "惠惠", "只会爆裂魔法的大法师", 4), item("n5", "达克妮丝", "越危险越兴奋的十字骑士", 5), item("n6", "维兹", "心地善良的巫妖", 9), item("n7", "御剑", "带着魔剑转生过来的勇者", 12)] },
    { kind: "line", items: [item("n8", "御剑线", "他以为和真虐待女神，处处找麻烦", 12), item("n9", "债务线", "打赢的代价变成一笔巨债", 15)] },
  ],
};
const broken = { id: "err", type: "error", body: "第 2 章生成中断：AI 额度已用完，已生成的 1200 字已保留。" };
const audit = { id: "audit", type: "question", title: "第 14 步靠「干部怕水」打赢，前面没有交代过他怕水。", free_text: true, skippable: true, link: step(14), options: [{ key: "solve", text: "解决", effect: "在第 11 步他上门的时候，让人看出他绕开水走" }, { key: "line", text: "留作故事线", effect: "他为什么怕水，以后再讲" }, { key: "ignore", text: "忽略" }] };
export const promote = { id: "up", type: "confirm", title: `把「${CARD_NAME}」升级为卷？`, body: "这张卡变成这一卷里的第一张。", changes: "多一份 AI 写的卷纲", keeps: "写好的章、剧情路线图、线、人物", input: { label: "卷名", placeholder: "可选" }, yes: "升级", busy_text: "正在升级…" };
// ---- AI 起草、等他定的三种卡，形状照接线对照。标题、标签是 book/inbox.js 换好的样子 ----
const idea = (type, label, title, draft, more = {}) => ({ id: "idea:" + draft.id, card_id: "k1", type, label, title, draft: { said: [], names: {}, can_finish: false, stage: null, ...draft }, ...more });
const stageBody = { name: "流民营地", situation: "一无所有的流民，营地的护罩只剩四天。", goal: "有口饭吃，弄清系统怎么给点", pace: "平稳", ending: "", refs: [], turns: [{ text: "在外面采果，撞上别的领主的兵", chapter_id: null }], before: "", last_after: "", last_ending: "", last_outcome: "", given: [] };
export const firstStage = idea("stage_card", "阶段卡 · AI 起草", "定第一张阶段卡", { id: "s1", kind: "stage", no: 1, body: stageBody });
export const nextStage = idea("stage_card", "阶段卡 · AI 起草", "定下一张阶段卡", {
  id: "s2", kind: "stage", no: 2, can_finish: true, names: { "seed:f1": "欠薇薇安一份人情", "person:p1": "苏清月" }, said: ["节奏松一点"],
  body: { ...stageBody, name: "领地考核", refs: ["seed:f1", "person:p1"], last_after: "有人管饭，绿品，有了自己的招", last_ending: "营地还是没了，他带着人逃进精灵村", last_outcome: "没办成，却得了别的" },
}, { last: { name: "流民营地", before: "没有住处，白品，一把剑都没有" } });
const addedTurn = idea("stage_card", "阶段卡 · AI 起草", "给「流民营地」加一个转折点", { id: "s3", kind: "stage", no: 1, stage: { id: "z1", n: 1, name: "流民营地", goal: "有口饭吃" }, body: { turns: [{ text: "护罩提前一天碎了", chapter_id: null }], why: "前面写过护罩越来越暗", given: [] } });
const ideasBody = {
  turn: "在外面采果，撞上别的领主的兵", given: [],
  ideas: [
    { text: "去清村外两窝怪，攒点、练新招", kinds: ["成长"], viewpoint: "", why: "考核前他得更强。", uses: [], advance: true, ends_stage: false },
    { text: "莎莎拉他去集市，回来听说有人悬赏他", kinds: ["关系", "麻烦"], viewpoint: "", why: "苏清月第 9 章以后没露面，还在找他。", uses: ["person:p1"], advance: false, ends_stage: false },
    { text: "黑旗领的人翻出那张悬赏令", kinds: ["他人视角"], viewpoint: "苏清月", why: "四位神第 22 章埋下的，到现在没再提。", uses: ["seed:f2"], advance: false, ends_stage: true },
  ],
};
export const chapterIdeas = idea("chapter_ideas", "定这一章", "第 27 章写什么？", { id: "c1", kind: "chapter", no: 27, stage: { id: "z1", n: 1, name: "流民营地", goal: "有口饭吃，弄清系统怎么给点" }, names: { "person:p1": "苏清月", "seed:f2": "四位神" }, body: ideasBody }, { ai: true });
export const turning = idea("turning_point", "转折点", "第 5 章：出了什么事，怎么选？", {
  id: "t1", kind: "turn", no: 5, stage: { id: "z1", n: 1, name: "流民营地", goal: "" },
  body: {
    what: "在外面采果，撞上「黑旗领」的一队兵。他们还没看见他。", turn: "撞上兵", points: [], names: [{ name: "黑旗领", what: "东边另一位领主的领地，头一次出现" }],
    options: [{ text: "跑回营地", effect: "兵会顺着脚印追来要保护费；营地的护罩只剩四天。" }, { text: "留下，听他们说结盟", effect: "知道黑旗领想要什么；苏清月会疑心他。" }, { text: "躲着，跟去看他们从哪来", effect: "摸清对面的底；今晚回不了营地，没有饭吃。" }],
  },
});
export const newStory = { id: "new:card", type: "story", label: "故事卡", title: "新建故事卡", called: "故事二", names: [CARD_NAME, ""] };
export const REF_GROUPS = [
  { name: "伏笔", items: Array.from({ length: 14 }, (_, i) => ({ ref: "seed:g" + i, name: i ? `第 ${i} 个还没收的伏笔` : "四位神", note: `第 ${i + 1} 章` })) },
  { name: "人物", items: [{ ref: "person:p1", name: "苏清月", note: "主要人物" }, { ref: "person:p2", name: "莎莎", note: "次要人物" }] },
  { name: "势力", items: [{ ref: "entry:e1", name: "黑旗领", note: "" }] },
  { name: "写过的事", items: [{ ref: "step:s1", name: "他把石斧埋在营地门口，谁也没告诉，连莎莎也没有", note: "第 3 章" }] },
];
export const wholeCard = {
  id: "whole", type: "proposal", label: "故事卡", title: "因报忧的信件做出决断", work: true, body: "惠惠收到红魔之里的来信，说村子要没了。和真一行人陪她回去，发现信是芸芸写的小说。", yes: "采纳",
  details: [{ label: "第 1 步", text: "信里说村子要被魔王军攻下" }, { label: "第 2 步", text: "和真不想去，被三个人架上马车" }, { label: "第 3 步", text: "到了才知道村子好好的" }],
};
export const edited = {
  id: "edit", type: "proposal", label: "修改设定", title: "爆裂魔法", work: true, link: "entry:d1",
  diff: [{ name: "代价", before: "放完会很累", after: "放完当场倒地，一天只能放一发" }, { name: "学习条件", before: "", after: "大法师才能学" }],
};
const openQuestion = { id: "open", type: "question", title: "这一卷开头出了什么事？", skippable: true, progress: { n: 2, of: 8 } };

const NOTES = [
  { id: "t1", kind: "步", where: "第 5 步", text: "达克妮丝提前到酒馆里出现", link: step(5) },
  { id: "t2", kind: "步", where: "第 9 步", text: "维兹先道歉再说话", link: step(9) },
  { id: "t3", kind: "正文", where: "第 6 章 · 第 3 段", text: "这一段太长，拆开写", link: "chapter:c6" },
];

const autoReport = {
  id: "ra", kind: "report", title: "推演完成，共 15 步", change_id: "g1",
  sections: [
    { kind: "changed", rows: [{ text: "剧情路线图多了 15 步", link: "card:k1" }] },
    { kind: "picked", rows: ["去公会登记", "打工还钱", "招队友", "让惠惠试一发", "留下达克妮丝", "学窃盗", "去抓高丽菜", "用日本知识赚钱", "放过维兹", "让惠惠每天去轰古城", "找解咒的办法", "先偷剑再卖掉", "正面应战", "用水对付他"].map((t, i) => ({ text: `第 ${i + 1} 步 ${t}`, link: step(i + 1) })) },
    { kind: "solved", rows: [{ text: "第 14 步「干部怕水」前面没交代，已经在第 11 步补上", link: step(11) }] },
    { kind: "added", summary: "10 样新内容", rows: batch.groups.flatMap((g) => g.items).map((it) => ({ text: it.name, link: it.link })) },
    { kind: "kept", rows: [{ text: "暂无已写章节" }] },
  ],
};
const notesReport = {
  id: "rn", kind: "report", title: "3 条意见：改了 2 条，没改 1 条", next: { text: "检查第 6 章是否需要修改", link: "chapter:c6" },
  sections: [
    { kind: "changed", rows: [{ text: "第 5 步，达克妮丝提前到酒馆里出现", link: step(5) }, { text: "第 9 步，维兹先道歉再说话", link: step(9) }] },
    { kind: "kept", rows: [{ text: "第 16 步，找不到这一步，这张卡只有 15 步" }, { text: "第 6 章正文没动，但它对应的第 5 步改了，可能对不上" }] },
  ],
};
const WRITE_2 = { kind: "write", label: "写第 2 章", target: "card:k1" };
const chapterReport = { id: "rc", kind: "report", title: "第 1 章写完了。", body: "和真和阿克娅到了冒险者公会，却连登记费都交不起；阿克娅去讨来了钱。", link: "chapter:c1", sections: [], step: WRITE_2, next: { action: WRITE_2.label }, change_id: "g1" };

const now = Date.now();
const ago = (days, minutes = 0) => new Date(now - days * 86400000 - minutes * 60000).toISOString();
export const SESSIONS = [
  { id: "a", title: CARD_NAME, last_used: ago(0, 1), started_on: "card:c1" },
  { id: "b", title: "魔剑归谁", last_used: ago(1), started_on: "lines" },
  { id: "c", title: "巫妖店主的来历", last_used: ago(4), started_on: "world" },
  { id: "d", title: "第一张卡在哪里收尾", last_used: ago(9), started_on: "card:c1" },
];
const manySessions = Array.from({ length: 60 }, (_, i) => ({ id: "m" + i, title: i % 7 ? `第 ${i} 次讨论` : "名字特别长的一次对话，讲的是和真怎么在王都赚到第一笔钱又怎么赔光", last_used: ago(i), started_on: ["world", "volume:v1", "card:c1"][i % 3] }));

// 很长的对话：说话、已改、做过的事、交代卡混着
export function longThread(n) {
  const reply = "这里可以分三步走：\n\n1. **先让他赚到钱**，数目要小；\n2. 再让队友闯祸；\n3. 最后只剩一条路。\n\n> 欠债是这张卡的主线，每一步都往上加。\n\n要不要把第 7 步也改成这样？";
  return Array.from({ length: n }, (_, i) => {
    const id = "h" + i;
    if (i % 10 === 4) return { id, kind: "change", text: `已改：第 ${i} 步的结果`, change_id: "g1", link: step(3), diff: [{ before: "他赢了", after: "他赢了，但是剑断了" }] };
    if (i % 10 === 7) return { ...picked, id };
    if (i % 50 === 9) return { ...notesReport, id };
    return i % 2 ? { id, kind: "ai", text: `（${i}）${reply}` } : { id, kind: "author", text: `第 ${i} 句：这一步还是太顺了，能不能让他再吃点亏？`, can: ["rewind", "fork"] };
  });
}

const place = `故事卡 · ${CARD_NAME}`;
// step 是最上面那个框：该做什么；正在干活、等他定、没有事做各是一个样子
const TODO = { state: "todo", small: "下一步", text: "定第 5 章", tip: "", button: "去做" };
const HERE = { state: "here", small: "等你定", text: "在下面这张卡上", tip: "", button: "去看" };
const RUNNING = { state: "running", small: "正在", text: "写第 5 章", tip: "", button: "停" };
const base = (extra) => ({ rows: [], cards: [], job: null, reply: null, sessions: SESSIONS, sessionId: "a", state: "ready", error: "", edits: editsOf(0), step: extra.cards?.length ? HERE : extra.job ? RUNNING : TODO, composer: { place, quotes: [], notes: [] }, ...extra });

// 左边改过的几处，形状照 GET /edits。n 是第几处（大的新），kind 轮着来
const EDIT_TEXTS = { add: "不要一开始就给主角靠山", edit: "渡口的规矩：天黑以后只收铜钱", del: "主角自幼被渡口的老板收养" };
const EDIT_WHERE = { add: "世界观 · 我的要求", edit: "世界观 · 渡口", del: "人物 · 阿满" };
export const editOf = (n, more = {}) => {
  const kind = more.kind || ["add", "del", "edit"][n % 3];
  return { id: "e" + n, kind, text: EDIT_TEXTS[kind], before: kind === "edit" ? "渡口的规矩：天黑以后不开船" : "", where: EDIT_WHERE[kind], ref: kind === "del" ? "page:world" : "entry:x" + n, read: false, direct: false, changes: ["g" + n], time: "", ...more };
};
// total 处，其中 read 处读过、direct 处直接改好；清单和后端一样最多给 200 处
export function editsOf(total, { read = 0, direct = 0 } = {}) {
  const items = Array.from({ length: total }, (_, i) => editOf(total - i, i >= total - read ? { read: true } : i >= total - read - direct ? { read: true, direct: true } : {}));
  return { unread: total - read - direct, total, last_batch: items.filter((x) => x.read && !x.direct).slice(0, 3).map((x) => x.id), items: items.slice(0, 200) };
}

// 每一格：名字 → {title, wide, short, …数据}。canvas 是画布上同一个场景的按钮名
export const CASES = {
  start: base({ title: "从头开始", canvas: "从头开始", rows: [{ id: "p0", kind: "pointer", text: "想让 AI 来推", action: "让 AI 推 ›" }] }),
  pushing: base({ title: "正在推", canvas: "正在推", rows: [started], job: { kind: "push", n: 2, of: 15, phase: "event" } }),
  choose: base({ title: "等你挑", canvas: "等你挑", rows: [started], cards: [question] }),
  rule: base({ title: "批准新规则", canvas: "批准新规则", rows: [started, picked, said, heard], cards: [rule] }),
  finished: base({ title: "推完交代", canvas: "推完交代", rows: [started, picked, said, heard, ruled, pushReport], cards: [batch] }),
  batch: base({ title: "批准新内容", canvas: "批准新内容", rows: [started, picked, said, heard, ruled, pushReport], cards: [batch] }),
  several: base({ title: "好几件一起等着", canvas: "好几件一起等着", rows: [started, picked, said, heard], cards: [rule, audit, broken] }),
  notesdone: base({ title: "按意见改完", canvas: "按意见改完", rows: [notesReport] }),
  auto: base({ title: "完全不问推完", canvas: "完全不问推完", rows: [started, autoReport] }),
  promote: base({ title: "升级", canvas: "升级", rows: [{ id: "u1", kind: "author", text: "升级" }], cards: [promote] }),
  error: base({ title: "出错", canvas: "出错", next: WRITE_2, rows: [chapterReport], cards: [broken] }),
  stage: base({ title: "定第一张阶段卡", canvas: "", rows: [], cards: [firstStage] }),
  stagenext: base({ title: "定下一张阶段卡", canvas: "", rows: [], cards: [nextStage] }),
  addturn: base({ title: "给阶段加一个转折点", canvas: "", rows: [], cards: [addedTurn] }),
  ideas: base({ title: "定这一章", canvas: "", rows: [], cards: [chapterIdeas] }),
  turning: base({ title: "转折点怎么选", canvas: "", rows: [], cards: [turning] }),
  rethinking: base({ title: "照意见重来，AI 正在想", canvas: "", rows: [], cards: [{ ...chapterIdeas, busy: "想这一章写什么" }], job: { kind: "outline", act: "chapter" } }),
  story: base({ title: "新建故事卡", canvas: "", rows: [], cards: [newStory] }),
  whole: base({ title: "整卡建议", canvas: "", rows: [heard], cards: [wholeCard] }),
  edited: base({ title: "改前改后", canvas: "", rows: [heard], cards: [edited] }),
  open: base({ title: "开放问", canvas: "", rows: [{ id: "o1", kind: "ai", text: "湿新娘只指下游，记下了。这一卷开头出了什么事？想不到就说你来。" }], cards: [openQuestion] }),
  talk: base({
    title: "说话的各种行", canvas: "",
    rows: [
      { id: "k0", kind: "hint", text: "较早的内容已压缩为摘要" },
      { ...said, quote: "第 5 步：女骑士来应征" },
      { id: "k1", kind: "ai", thought: { text: "先看第 4 步的结果，惠惠只会一招。\n再看达克妮丝要不要提前。", seconds: 12 }, text: "可以。**惠惠**只会一招：\n\n- 一天一发\n- 放完就倒\n\n要不要让达克妮丝也早一点出场？" },
      { id: "k2", kind: "hint", text: "查过技巧：代价递增" },
      { id: "k3", kind: "change", text: "已改：第 5 步的变故", change_id: "g1", link: step(5), diff: [{ name: "变故", before: "女骑士来应征", after: "女骑士在酒馆里拦住他们，非要加入" }] },
      { id: "k4", kind: "change", text: "已改：第 9 步的选择", undone: true },
      { id: "k5", kind: "done", mark: "no", text: "已忽略 · 死亡宣告", change_id: "g1" },
      { id: "k6", kind: "pointer", text: "查出 3 个问题", action: "查看 ›", link: "card:k1" },
      { id: "k7", kind: "pointer", mark: "pause", text: "停在第 5 步", action: "接着推 ›" },
      { id: "k8", kind: "error", text: "回复中断：服务商返回 429，请求过于频繁。", retry: true },
      { id: "k9", kind: "author", text: "那就让她早点来", queued: true, can: ["rewind", "fork"] },
    ],
    composer: { place, quotes: [{ id: "q1", label: "第 5 步" }, { id: "q2", label: "引用：女骑士站在酒馆门口，盔甲上全是泥，说她无论如何都要加入这支队伍" }], notes: NOTES, handoff: "先按 3 条意见修改，再继续往下" },
  }),
  replying: base({ title: "AI 正在回复", canvas: "", rows: [said, { id: "s1", kind: "ai", text: "", thought: { text: "先看第 4 步。", running: true }, streaming: true }], reply: {} }),
  empty: base({ title: "新对话", canvas: "", sessionId: "", step: { ...TODO, state: "idle", text: "暂无" }, composer: { place: "线库 · 故事线", quotes: [], notes: [] } }),
  loading: base({ title: "正在读取", canvas: "", state: "loading", sessions: null }),
  loaderror: base({ title: "读不出来", canvas: "", state: "error", error: "对话读取失败：无法连接本机服务。" }),
  long: base({
    title: "文字很长、很多", canvas: "", sessions: manySessions, sessionId: "m0",
    rows: [{ id: "l1", kind: "author", text: LONG }, { id: "l2", kind: "ai", text: LONG + "\n\nhttps://example.invalid/" + "a".repeat(120) }, { ...picked, id: "l3", text: LONG, answer: LONG }, { id: "l4", kind: "change", text: LONG, change_id: "g1", link: step(1) }, { ...pushReport, id: "l5", title: LONG }],
    cards: [{ ...batch, id: "lb", title: "有 36 项新内容待确认", groups: ["setting", "person", "line", "resource"].map((kind) => ({ kind, items: Array.from({ length: 9 }, (_, i) => item(kind + i, i % 3 ? "长名字的东西" : "名字特别特别长的一样新东西需要换行", i % 2 ? LONG.slice(0, 80) : "短", 1)) })) }, { ...rule, id: "lr", title: LONG }],
    step: { ...TODO, text: LONG.slice(0, 80) }, composer: { place: `④ ${LONG.slice(0, 60)}`, quotes: [], notes: Array.from({ length: 30 }, (_, i) => ({ ...NOTES[i % 3], id: "ln" + i })) },
  }),
  onebyone: base({ title: "逐条确认的一批，他自己点开", canvas: "", step: TODO, unsure: { count: 7, link: "entry:x1" }, rows: [heard], edits: editsOf(3), cards: [{ ...batch, one_by_one: true }] }),
  edits: base({ title: "左边改过几处", canvas: "", rows: [said, heard], cards: [question], edits: editsOf(7, { read: 2, direct: 1 }) }),
  editsnarrow: base({ title: "左边改过几处，聊天栏窄", canvas: "", narrow: true, rows: [said, heard], cards: [firstStage], edits: editsOf(7, { read: 2, direct: 1 }) }),
  editsnotes: base({ title: "左边改过几处，又有意见和引用", canvas: "", narrow: true, rows: [said], edits: editsOf(120), composer: { place, quotes: [{ id: "q1", label: "第 5 步" }], notes: NOTES, handoff: "先按 3 条意见修改" } }),
  notice: base({ title: "AI 主动接话", canvas: "", rows: [said, { id: "n1", kind: "notice", uuid: "nu", text: "你加了 2 条要求", can: ["rewind", "fork"] }, { id: "n2", kind: "ai", text: "明白了：他一上来谁也靠不上。现在写的「老板收养他」和这一条对不上，要改的话我提一条建议给你。" }], cards: [question] }),
  thread: base({ title: "500 条", canvas: "", rows: longThread(500) }),
  wide: base({ title: "内容收起，聊天撑满", canvas: "", wide: true, rows: [started, picked, said, heard, ruled, pushReport], cards: [question] }),
};
