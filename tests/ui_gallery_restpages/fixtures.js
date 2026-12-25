// 演示页用的写死的数据。不进正式软件。形状和各组件开头注释里写的一样。

const LONG = "一条名字特别特别特别特别特别特别特别特别特别长的";
const PROSE = "他站在公会门口数了一遍口袋里的硬币，又数了一遍，数目没有变多。";

export const CARDS = [
  { id: "c1", name: "欠债三亿的冒险者", premise: "", chapters: [1, 20] },
  { id: "c2", name: "中二病也想当魔女", premise: "", chapters: [21, 28] },
  { id: "c3", name: "废柴四重奏", premise: "", chapters: [29, 34] },
  { id: "k1", name: "因报忧的信件做出决断", premise: "", chapters: [35, 39] },
  { id: "k2", name: "在囧不可言的村里稍事休息", premise: "", chapters: [40, 45] },
  { id: "c4", name: "", premise: "王女想听冒险故事，把和真一行请去吃饭，和真却被一起带去了王都。", chapters: null },
];
export const PROGRESS = { last: 42, ranges: [[1, 14], [21, 32], [35, 42]] };

let stepId = 0;
const step = (card_id, chapters, event, choice, ok, text, more = {}) => {
  const { tone = null, extra = "", relations = [] } = more;
  stepId += 1;
  return { id: "s" + stepId, order: chapters ? chapters[0] : 1000 + stepId, card_id, chapters, event, choice, result: ok === null ? null : { ok, text, tone, extra }, relations };
};

export const lines = () => [
  { id: "army", name: "魔王军线", color: "#A9713F", intro: "魔王军的干部一个接一个找上门，和真一伙躲不开。", closed: false, end_step_id: null, people: ["和真", "惠惠", "贝尔迪亚"], steps: [
    step("c1", [11, 11], "想接点简单任务，干部却住进古城，简单任务全没了", "觉得和自己无关", false, "还是惹上了"),
    step("c1", [12, 13], "惠惠天天去轰古城，干部找上门，对达克妮丝下了死亡宣告", "商量闯城", true, "诅咒解掉了", { tone: "bad", extra: "把干部彻底惹上了" }),
    step("c1", [16, 16], "干部又来了，不死骑士全追着阿克娅跑", "引出城，让惠惠轰", true, "不死骑士全灭了"),
    step("c1", [17, 19], "干部亲自动手，御剑的魔剑也砍不动它，城门眼看守不住了", "偷走它的头", true, "干部被净化", { relations: [{ kind: "hit", line_id: "sword" }, { kind: "spawn", line_id: "debt" }] }),
    step("k2", [42, 42], "第二位干部盯上了红魔之里", "先带村民撤走", true, "人都救出来了"),
  ] },
  { id: "debt", name: "债务线", color: "#8A8A35", intro: "打赢的代价变成一笔巨债，推着和真不得不去打魔王。", closed: false, end_step_id: null, people: ["和真"], steps: [
    step("c1", [20, 20], "城墙被水冲垮，赔偿全算在和真头上", "先认下来", true, "没有被抓"),
    step("c2", [22, 22], "领主上门催债，要拿房子抵", "找凭据拖时间", false, "只拖了三天"),
    step("c3", [29, 29], "巴尼尔拿着借据来谈生意", "用发明还债", true, "债还清一半"),
  ] },
  { id: "wiz", name: "维兹线", color: "#4E8C84", intro: "心肠很好的巫妖维兹，身上有件没说出口的事。", closed: false, end_step_id: null, people: ["维兹", "阿克娅"], steps: [
    step("c1", [10, 10], "墓地里遇到巫妖，她说自己在镇上开了家店", "放她走", true, "多了一个熟人"),
    step("c2", [22, 22], "在店里认出她是干部之一", "替她瞒着", true, "拿到了情报"),
  ] },
  { id: "sword", name: "御剑线", color: "#6B4A35", intro: "另一个转生者御剑以为和真虐待女神，处处找他麻烦。", closed: false, end_step_id: null, people: ["御剑", "阿克娅"], steps: [
    step("c1", [14, 14], "御剑当街拦人，要和真放了阿克娅", "用窃盗偷他的剑", true, "赢了，剑归和真"),
  ] },
  { id: "job", name: "登记费", color: "#B5935A", intro: "没有登记费，当不了冒险者。", closed: true, end_step_id: "s13", people: ["和真"], steps: [
    step("c1", [1, 1], "登记要钱，两个人一分没有", "让阿克娅去借", true, "借到了两千"),
    step("c1", [3, 3], "工地干了两星期，钱还是不够", "再干一个月", true, "攒够了"),
  ] },
];

const at = (no) => ({ chapter_id: "ch" + no, no });
const seed = (id, text, planted, closed, closed_text, line_id, plan) => ({ id, text, planted: at(planted), closed: closed ? at(closed) : null, planned_close: plan ? at(plan) : null, closed_text, line_id });
export const seeds = () => [
  seed("f1", "不打倒魔王，阿克娅回不了天界", 1, 0, "", null),
  seed("f2", "和真的幸运高得离谱", 2, 7, "窃盗一偷一个准", null),
  seed("f3", "达克妮丝从来不提自己家里", 6, 0, "", null),
  seed("f4", "克莉丝说下次要和真请她喝酒", 7, 0, "", null),
  seed("f5", "惠惠一发钱就往老家寄", 8, 40, "村里的房子是她寄钱修的", null),
  seed("f6", "维兹说自己在镇上开了家店", 10, 22, "店里全是没人买的东西", "wiz"),
  seed("f7", "干部住进了古城", 11, 0, "", "army", 19),
  seed("f8", "贝尔迪亚下了死亡宣告", 13, 14, "被阿克娅解掉", "army"),
  seed("f9", "房子里总有小女孩的笑声", 23, 25, "是一只爱听故事的幽灵", "sword"),
  seed("f10", "惠惠的黑猫会飞", 24, 0, "", null),
  seed("f11", "红魔之里有件没人会用的旧兵器", 41, 0, "", "army"),
];
export const PENDING = [{ id: "p1", name: "干部为什么怕水", intro: "贝尔迪亚怕水，背后有一段没讲的事。", source: "来源：第 17 章的审核问题" }];

// 压力书：1200 章、40 条线、120 条伏笔、一条线 37 步，名字和介绍都很长
export function bigLibrary() {
  const cards = Array.from({ length: 60 }, (_, i) => ({ id: "b" + i, name: i % 9 === 4 ? "" : `第 ${i + 1} 张故事卡${i % 7 === 3 ? "，" + LONG + "卡名" : ""}`, premise: "没起名的卡只有梗概，" + PROSE, chapters: [i * 20 + 1, i * 20 + 20] }));
  const colors = ["#A9713F", "#4E8C84", "#8A8A35", "#5F7F9E", "#6B4A35", "#B5935A", "#8FA39B", "#3F6B73", "#7A8F4E", "#C08A6A"];
  const many = Array.from({ length: 40 }, (_, i) => {
    const count = i === 0 ? 37 : i % 6;
    const steps = Array.from({ length: count }, (_, k) => {
      const from = i === 0 ? 11 + k * 32 : 40 + i * 9 + k * (3 + i * 5);
      return step("b" + Math.min(59, Math.floor((from - 1) / 20)), [from, from + (k % 3)], k % 4 === 1 ? "变故写得特别长，" + PROSE + PROSE : `第 ${k + 1} 次有人找上门来`, k % 5 === 2 ? "选择也写得很长，" + PROSE : "先应下来再说", (k * 7 + i) % 3 !== 0, k % 4 === 2 ? "结果很长，" + PROSE : "暂时过去了", k % 3 ? {} : { tone: k % 2 ? "good" : "bad", extra: "又添了一件没料到的事，" + PROSE, relations: [{ kind: "hit", line_id: "x" + ((i + k + 1) % 40) }] });
    });
    if (i === 0) steps.push(step("b59", null, "还没分章的一步", "", null, ""));
    return { id: "x" + i, name: i % 8 === 5 ? LONG + "故事线" : `${["边境走私", "王都疑云", "旧友重逢", "失落的神器", "商会倾轧"][i % 5]}${i + 1}`, color: colors[i % colors.length], intro: i % 4 ? "一条用来测试的线。" : "介绍也写得特别长，" + PROSE + PROSE, closed: i % 3 === 2 && count > 0, end_step_id: null, people: i % 4 ? ["和真"] : ["和真", "阿克娅", "惠惠", "达克妮丝", "名字很长很长很长的路人甲", "御剑", "维兹"], steps };
  });
  const manySeeds = Array.from({ length: 120 }, (_, i) => {
    const planted = 1 + i * 9;
    const gap = [2, 20, 300, 0, 0, 1000][i % 6];
    const close = gap && planted + gap <= 1187 ? planted + gap : 0;
    return seed("g" + i, i % 10 === 3 ? "伏笔写得特别长，" + PROSE + PROSE : `第 ${i + 1} 条伏笔`, planted, close, close ? "回收了，" + (i % 5 ? "一句话。" : PROSE + PROSE) : "", i % 3 ? "x" + (i % 40) : null, i % 6 === 4 ? 1192 : 0);
  });
  return { cards, lines: many, seeds: manySeeds, progress: { last: 1187, ranges: [[1, 1187]] }, pending: PENDING };
}

// ---- 正文 ----

const TITLES = ["登记费", "最弱的职业", "工地两星期", "巨型蟾蜍", "只会爆裂魔法", "女骑士来应征", "窃盗", "高丽菜收获祭", "日本知识", "墓地的巫妖", "古城来了干部", "每日一发", "贝尔迪亚上门", "湖里的女神"];
const chapters = (from, to, titles = []) => Array.from({ length: to - from + 1 }, (_, i) => ({ id: "ch" + (from + i), no: from + i, card_no: i + 1, title: titles[i] || "" }));
const card = (id, name, chaps, missing = [], premise = "") => ({ type: "card", id, name, premise, chapters: chaps, missing });
export const toc = () => [
  card("c1", "欠债三亿的冒险者", chapters(1, 14, TITLES), [{ from: 15, to: 20 }]),
  card("c2", "中二病也想当魔女", chapters(21, 28)),
  card("c3", "废柴四重奏", chapters(29, 32), [{ from: 33, to: 34 }]),
  { type: "volume", id: "v1", name: "爆裂红魔", cards: [
    card("k1", "因报忧的信件做出决断", chapters(35, 39)),
    card("k2", "在囧不可言的村里稍事休息", chapters(40, 42), [{ from: 43, to: 45 }]),
    card("k3", "为可恨的遗物献上爆焰", [], [{ from: null, to: null }]),
  ] },
  card("c4", "", [], [{ from: null, to: null }], CARDS[5].premise),
];
export const bigToc = () => Array.from({ length: 30 }, (_, i) => card("t" + i, i % 6 === 2 ? LONG + "故事卡" : `第 ${i + 1} 张故事卡`, chapters(i * 40 + 1, i * 40 + 40).map((c) => ({ ...c, title: c.no % 7 === 3 ? LONG + "章名" : "章名 " + c.no }))));
// 一张卡中间有洞；后一张前面还有阶段没成章，只有卡里的章号
export const holedToc = () => [
  card("h1", "中间有两章没写", [...chapters(1, 5, TITLES), ...chapters(8, 10)], [{ from: 6, to: 7 }, { from: 11, to: null }]),
  card("h2", "只有卡里的章号", chapters(1, 3).map((c) => ({ ...c, id: "n" + c.no, no: null })), []),
];
export const TEXT = [
  "和真把那句话在心里过了一遍，还是没过去。", "「登记……要钱？」", "「是的，两位一共两千艾莉丝。」柜台后的姐姐笑得很和气，「交完就能发冒险者卡片了。」",
  "他摸了摸运动服的口袋。左边是空的，右边也是空的。他来这个世界的时候，身上只带了两样东西：一身运动服，和旁边这位女神。",
  "「阿克娅，」他压低声音，「你有钱吗？」", "「我是女神，」阿克娅理直气壮，「女神出门为什么要带钱？」",
  "公会里很热闹，烤肉和麦酒的味道一阵一阵飘过来，和真的肚子跟着叫了一声。他原本想得很好：先登记，再接任务，打几只史莱姆，攒钱换装备，照着游戏的顺序一步一步来。没有哪个游戏会在第一步就问玩家要钱。",
  "他把阿克娅拉到墙角，指了指靠窗那桌一位看起来很好说话的老人。", "「你去。」", "「我去干什么？」", "「你不是女神吗，」和真说，「让他信你一次。」",
].join("\n\n");
export const PEOPLE = [
  { id: "u1", name: "和真", in_chapter: true, abilities: [{ id: "a1", name: "窃盗" }, { id: "a2", name: "初级魔法" }], resources: [{ id: "r1", name: "艾莉丝" }] },
  { id: "u2", name: "阿克娅", in_chapter: true, abilities: [{ id: "a3", name: "净化" }], resources: [] },
  { id: "u3", name: "惠惠", in_chapter: false, abilities: [{ id: "a4", name: "爆裂魔法" }], resources: [] },
  { id: "u4", name: "达克妮丝", in_chapter: false, abilities: [], resources: [] },
];
export const MANY_PEOPLE = Array.from({ length: 40 }, (_, i) => ({ id: "q" + i, name: i % 9 === 4 ? "名字特别特别特别特别特别特别长的路人" + i : "路人" + (i + 1), in_chapter: i > 35, abilities: Array.from({ length: 12 }, (_, k) => ({ id: `q${i}a${k}`, name: "技能" + (k + 1) })), resources: [] }));

// ---- 书架 ----

const ago = (days, h = 21, m = 40) => {
  const d = new Date();
  d.setDate(d.getDate() - days);
  d.setHours(h, m, 0, 0);
  return d.toISOString();
};
const book = (id, name, days, where, count) => ({ id, name, created: ago(days + 30), last_opened: ago(days), where, chapters: count, broken: null });
export const books = () => [
  book("b1", "为美好的世界献上祝福！", 1, { card: "欠债三亿的冒险者", chapter_no: 14, chapter_title: "湖里的女神" }, 34),
  book("b2", "序列公路求生", 3, { card: "监狱篇", chapter_no: 61, chapter_title: "" }, 61),
  book("b3", "冒姓琅琊", 9, { card: "尚书之争", chapter_no: 22, chapter_title: "" }, 22),
  book("b4", "", 38, null, 0),
];
export const BROKEN = [
  { id: "x1", name: "很早以前写的那本", created: ago(300), last_opened: ago(200), where: null, chapters: 0, broken: { reason: "这本书是第 22 版的格式，当前软件不能打开。请先用旧版软件升级。" } },
  { id: "x2", name: "", created: ago(300), last_opened: null, where: null, chapters: 0, broken: { reason: "书的文件已损坏：database disk image is malformed" } },
];
export const manyBooks = () => [
  ...Array.from({ length: 20 }, (_, i) => ({ ...books()[i % 4], id: "m" + i, last_opened: ago(i), ...(i === 5 ? { name: LONG + "书名", where: { card: LONG + "故事卡", chapter_no: 1187, chapter_title: "" }, chapters: 1187 } : {}) })),
  ...BROKEN,
];

// ---- 总览 ----

const leaf = (id, name, state, count, planned, more = {}) => ({ type: "card", id, name, premise: "", state, chapters: count, planned_chapters: planned, ai_named: false, running: false, waiting: 0, is_current: false, ...more });
const tree = () => [
  leaf("c1", "欠债三亿的冒险者", "half", 14, 20, { is_current: true, waiting: 8 }),
  leaf("c2", "中二病也想当魔女", "done", 8, 8),
  leaf("c3", "废柴四重奏", "half", 4, 6),
  { ...leaf("v1", "爆裂红魔", "half", 8, 0), type: "volume", children: [
    leaf("k1", "因报忧的信件做出决断", "done", 5, 5), leaf("k2", "在囧不可言的村里稍事休息", "half", 3, 6), leaf("k3", "为可恨的遗物献上爆焰", "none", 0, 0),
    leaf("k4", "", "none", 0, 0, { premise: "红魔之里的危机解除了，惠惠要决定留在村里还是跟和真他们回去。" }),
  ] },
  leaf("c4", "", "none", 0, 0, { premise: CARDS[5].premise }),
];
export const overview = () => ({
  title: "为美好的世界献上祝福！", written_chapters: 34, words: 110000, waiting: 8,
  next: { title: "继续写第 15 章「魔剑勇者」", button: "写第 15 章", sub: "写到：欠债三亿的冒险者 · 第 14 章「湖里的女神」", at: ago(1), target: "chapter:ch15" },
  tree: tree(),
  world: { count: 84, pending: 6, last_changed: "阿克娅的净化" },
  lines: { count: 5, open: 4, recent: [{ id: "army", name: "魔王军线", color: "#A9713F", chapter_no: 42 }, { id: "sword", name: "御剑线", color: "#4E8C84", chapter_no: 14 }, { id: "debt", name: "债务线", color: "#8A8A35", chapter_no: 29 }] },
  usage: { today: 128000, total: 3200000, by_task: { world: 576000, push: 800000, audit: 64000, write: 1500000, after: 260000 } },
});
export const newOverview = () => ({
  title: "", written_chapters: 0, words: 0, waiting: 0, next: { title: "还在定世界观", button: "前往世界观", sub: "", at: null, target: "page:world" }, tree: [],
  world: { count: 0, pending: 0, last_changed: "" }, lines: { count: 0, open: 0, recent: [] }, usage: { today: 0, total: 0, by_task: {} },
});
export const bigOverview = () => {
  const o = overview();
  return {
    ...o, title: LONG + LONG + "书名", written_chapters: 1187, words: 3912345, waiting: 128,
    next: { ...o.next, title: "继续写第 1188 章「" + LONG + "章名」", sub: "写到：" + LONG + "故事卡 · 第 1187 章「" + LONG + "章名」" },
    tree: [...o.tree, ...Array.from({ length: 40 }, (_, i) => leaf("z" + i, i % 5 === 2 ? LONG + LONG + LONG + "故事卡" : `第 ${i + 1} 张`, "none", 0, 0))],
    world: { count: 2840, pending: 116, last_changed: LONG + "设定条目" },
    lines: { count: 40, open: 26, recent: o.lines.recent.map((l) => ({ ...l, name: LONG + "线", chapter_no: 1187 })) },
    usage: { today: 1280000, total: 320000000, by_task: { world: 1, push: 100, write: 160, chat: 60 } },
  };
};
