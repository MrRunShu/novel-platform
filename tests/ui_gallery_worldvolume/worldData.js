// 演示页用的假世界观。故事是为测试现编的，不出自任何书。形状和施工记录里给后端的清单一致。
import { refToken } from "../../frontend/js/worldpage/refs.js";
import { LIBRARY } from "./templateData.js";

const KINDS = [
  ["premise", "世界前提", "slab", "前", "时代、和现实差在哪、世界怎么变成这样的。所有条目的根。"],
  ["threats", "威胁", "file", "胁", "主角这一方要对付的东西，和它们的规矩：怎么伤人、人怎么躲。"],
  ["rules", "力量与规则", "law", "力", "世界的铁律，和读者默认的规则。一条一条，写章时 AI 不能写破。"],
  ["factions", "势力与种族", "fac", "势", "国家、组织、教派、种族都是这里的一条；人物挂在它们下面。"],
  ["places", "地点", "place", "地", "典型的地点，路怎么走、有多远。"],
  ["things", "物品与资源", "thing", "物", "货币、硬通货、稀缺物、奇物，以及现在在谁手里。"],
  ["daily", "日常与社会运转", "slip", "常", "普通人怎么过日子。不制造冲突，但写到了不能写错。"],
  ["secrets", "秘密与留白", "seal", "秘", "世界真相、谁知道；故意不说清的东西。"],
  ["history", "历史", "era", "史", "这个世界过去发生过的大事，按先后排。"],
].map(([builtin, name, look, initial, lead], i) => ({ id: i + 1, builtin, name, look, initial, lead }));

let nextId = 100;
const id = () => ++nextId;
const rule = (text, pending = false) => ({ id: id(), text, pending });
const entry = (kind, eid, name, one, rules = [], more = {}) => ({
  id: eid, kind_id: KINDS.find((k) => k.builtin === kind).id, name, one, when: "", tags: [], rules: rules.map((r) => (typeof r === "string" ? rule(r) : r)),
  relations: [], later: "", spare: false, pending: false, clash: "", changes: 0, notes: [], ...more,
});
const E = (eid, name) => refToken("entry:" + eid, name);
const P = (pid, name) => refToken("person:" + pid, name);

const ENTRIES = () => [
  entry("premise", 1, "海水不退", "四十年前的一场潮再没有退回去，陆地只剩山顶和高塔。", ["潮位每年还在涨一指", "没有人见过完整的旧地图"], { relations: ["entry:5", "entry:30"] }),
  entry("premise", 2, "灯灭就起雾", "有灯照着的水面才平静，灯一灭，雾就从水里长出来。", ["雾里不能喊人的名字", "天亮以后雾自己散"], { relations: ["entry:9"] }),
  entry("premise", 3, "岛要靠船连着", "每座岛只长一两样东西，缺的都得靠渡船换。", ["一座岛断船二十天就断粮"], { relations: ["entry:24", "entry:26"] }),
  entry("threats", 4, "雾里的渡口", "起雾时会多出一座本来没有的渡口，靠上去的船再没有回来。", ["它的灯是冷的，照不出影子", "不靠岸、不回答，它自己会退", "船上少一个人，它就会跟上来"], { relations: ["entry:2"], later: `第三卷里它会出现在白天。` }),
  entry("threats", 5, "潮虫", "跟着水位往上爬的虫群，吃木头也吃绳子。", ["怕桐油味", "只在换潮的两个时辰里动"]),
  entry("threats", 6, "收灯人", "趁夜偷灯去卖的人，比雾更叫人头疼。", ["只偷没人守的灯", "被抓住就把灯砸了"], { relations: ["entry:16"] }),
  entry("threats", 7, "断缆", "老缆绳会在满载时忽然断开，抽过来能要人命。", ["断之前会先发热"]),
  entry("rules", 8, "死人不上船", "死去的人不能用渡船运，要等专门的白船。", ["白船初一、十五各来一趟"]),
  entry("rules", 9, "守灯的人不能睡", "夜里守灯的人睡着，灯一定会灭。", ["两人一班，互相叫醒"], { relations: ["entry:2"] }),
  entry("rules", 10, "应承的事要当面说", "隔着水喊的话不算数，要上岸当面说一遍。"),
  entry("rules", 11, "换物不找零", "以物换物，差的部分记在下一趟，不当场补。", ["账由船上的人记，两边都认"]),
  entry("factions", 12, "南渡口", `在旧水塔下面讨生活的一群船工，靠四条渡船养活三座岛。`, ["先上老人和孩子，再上货", "谁的船漏了，全渡口一起补", "欠的船钱年底一起算"], { tags: ["船工", `同盟${E(14, "盐田")}`], relations: ["entry:11", "entry:14"], later: "他们会分成两拨，一拨跟着新船队走。" }),
  entry("factions", 13, "灯塔会", "管着十一座灯塔的老人们，灯油怎么分他们说了算。", ["一座塔两个守灯人"], { tags: ["组织"], relations: ["entry:24"] }),
  entry("factions", 14, "盐田", "在高地上晒盐的十几户人家，不爱和外面来往。", ["外人只能走到晒场边"], { tags: ["村子"] }),
  entry("factions", 15, "新船队", "带着铁皮船来抢生意的外来人，价钱低，规矩少。", [], { tags: [`敌对${E(12, "南渡口")}`] }),
  entry("factions", 16, "收灯的", "白天是补网的，夜里去偷灯。", [], { pending: true, tags: ["团伙"] }),
  entry("places", 17, "旧水塔", "南渡口的落脚处，塔身一半在水下，夜里亮着最旧的一盏灯。", ["塔顶能看见三座岛", "底下两层被水泡着，不能住人"], { relations: ["entry:12"] }),
  entry("places", 18, "灰石岛", "被潮水淹掉半边，只剩北坡还能住人。", ["北坡的井还能喝", "旧码头只露出一排桩子"], { relations: ["entry:5"], changes: 3 }),
  entry("places", 19, "长堤", "一条只在退潮时露出来的石头路，连着盐田和市集。", ["一天只能走两个时辰"]),
  entry("places", 20, "市集船", "六条旧船拴在一起，换东西的地方。", ["逢五逢十开", "不许点明火"], { relations: ["entry:11"] }),
  entry("places", 21, "白船坞", "停白船的地方，没有人愿意靠近。", ["门口的绳子不能跨"]),
  entry("things", 24, "灯油", "从鱼里熬出来的油，是最硬的钱。", ["一升能烧三夜", "掺了水会冒黑烟"], { relations: ["entry:13"] }),
  entry("things", 25, "黄铜哨", "只有守灯的人才能吹的哨子，吹响就要有人来。", ["吹三声是起雾，一长声是求救"], { rules: [rule("吹三声是起雾，一长声是求救"), rule("吹坏了要去灯塔会登记", true), rule("不能借给孩子玩", true)] }),
  entry("things", 26, "旧航图", "四十年前的一张水路图，水下的路标还对得上。", ["缺了右下角"], { clash: `「没有人见过完整的旧地图」和这一条对不上：这张图是不是完整的？` }),
  entry("things", 27, "桐油", "刷船用的，也能防潮虫。"),
  entry("daily", 28, "船钱怎么算", "人按趟算，货按篮算，孩子不要钱。", ["赊账要有人担保"]),
  entry("daily", 29, "一天两顿", "天亮一顿、收船一顿，都在塔下的大锅里盛。", ["守夜的人多一块饼"]),
  entry("daily", 22, "过潮节", "水位最低的那一天，全岛的人下到旧街上走一圈。", ["不许捡东西带走"]),
  entry("daily", 23, "写信", "信都交给船工带，念信也归船工。"),
  entry("secrets", 30, "潮是被放进来的", "四十年前不是天灾，是有人开了闸。", ["闸还在水底下，能关上"], { relations: ["entry:1"], later: "第四卷末由老人自己说出来。" }),
  entry("secrets", 31, "雾里是什么", "雾里的东西到底是什么，这本书不解释。", []),
  entry("secrets", 32, "第三盏灯", "沉灯坳水底有一盏一直亮着的灯，是阿汀的父亲放的。", ["知道的人只剩两个"]),
  entry("history", 33, "大潮", "一夜之间水漫过了所有平地。", ["活下来的都在高处"], { when: "四十年前" }),
  entry("history", 34, "灯塔会成立", "活下来的人发现灯能压住雾，开始有人专门守灯。", ["第一盏灯就在旧水塔上"], { when: "三十八年前", relations: ["entry:13"] }),
  entry("history", 35, "断灯那一夜", "三座塔同时灭了灯，少了两百多个人。", ["从那以后才有两人一班"], { when: "九年前", relations: ["entry:9"] }),
  entry("premise", 36, "鸟不落水", "所有的鸟都不肯停在水面上。", [], { spare: true }),
  entry("places", 37, "铁桥", "只剩两个桥墩的旧桥。", [], { spare: true }),
  entry("places", 38, "沉灯坳", "水最深的一段，灯放下去看不到底。", [], { spare: true }),
];

const SYSTEMS = () => [
  {
    id: 1, name: "守灯", target: "人", text: `守得住越大的灯，就能在越深的雾里走。${E(24, "灯油")}耗得也越快。`,
    layers: [{ name: "路子", shared: false }, { name: "几级灯", shared: false }, { name: "火候", shared: true, items: [
      { id: "h1", name: "刚接手", text: "", range: null, unit: "", before: null, later: "", items: [] },
      { id: "h2", name: "烧得稳", text: "灯不会自己灭，但人开始睡不踏实。", range: null, unit: "", before: "h1", later: "", items: [] },
      { id: "h3", name: "收放自如", text: "", range: null, unit: "", before: "h2", later: "", items: [] },
    ] }],
    items: [
      { id: "a", name: "引路灯", text: "给船照路的一支。", range: null, unit: "", before: null, later: "", items: [
        { id: "a1", name: "一级 提灯", text: "", range: null, unit: "", before: null, later: "", items: [] },
        { id: "a2", name: "二级 桅灯", text: "", range: null, unit: "", before: "a1", later: "", items: [] },
        { id: "a3", name: "三级 塔灯", text: "能照出一条不起雾的水路。代价：守灯的那一夜记不清白天的事。", range: null, unit: "", before: "a2", later: "再往上一级需要用自己的名字去换。", items: [] },
        { id: "a4", name: "四级 海灯", text: "", range: null, unit: "", before: "a3", later: "", items: [] },
        { id: "a5", name: "五级 不灭灯", text: "", range: null, unit: "", before: "a4", later: "", items: [] },
      ] },
      { id: "b", name: "守夜灯", text: "", range: null, unit: "", before: null, later: "", items: [] },
      { id: "c", name: "寻人灯", text: "", range: null, unit: "", before: null, later: "", items: [] },
    ],
  },
  { id: 2, name: "水性", target: "人", text: "", layers: [{ name: "本事", shared: false }], items: [{ id: "w1", name: "闭气", text: "", range: [1, 12], unit: "分", before: null, later: "", items: [] }] },
];

const item = (column, name, more = {}) => ({ id: id(), column, name, ref: "", value: null, unit: "", good: null, status: null, changes: 0, last_chapter: 0, proposal: null, ...more });
// 四栏文字；identityChanges：身份变过几次
const texts = (identity = "", secret = "", last_resort = "", stance = "", identityChanges = 0) =>
  [["identity", "身份", identity], ["secret", "秘密", secret], ["last_resort", "底牌", last_resort], ["stance", "立场", stance]].map(([key, label, text]) => {
    const changes = key === "identity" ? identityChanges : 0;
    return { key, label, text, changes, last_chapter: changes ? 61 : 0 };
  });
const person = (pid, name, tier, one, home, more = {}) => ({
  id: pid, name, tier, one, way: "", later: "", pending: false, tags: [], main_affiliation: home, other_affiliations: [], affiliation_changes: 0,
  texts: texts(), items: [], relations: [], lines: [], notes: [], ...more,
});
const relation = (rid, to, now, changes = 0, last = 0) => ({ id: rid, to, to_name: "", now, changes, last_chapter: last });

const PEOPLE = () => [
  person(1, "沈渡", "lead", "嘴上只认船钱，却把每一个答应过的人都送到岸的摆渡人", 12, {
    tags: ["嘴硬", "守信", "怕欠人情"], way: "先谈价钱再动桨；一旦开口答应，就再也不提钱。",
    later: `会用一段自己最要紧的记忆，去换${E(30, "潮是被放进来的")}的答案。`,
    texts: texts(`南渡口的摆渡人，跑最远的一条线，眼下被${E(13, "灯塔会")}催着还灯油。`, "他的船底藏着一件三年没送出去的旧货，收件人是个死人。", "舵柄里还藏着半管没人知道的灯油。", "答应过的人要送到，别的都可以谈。", 1),
    items: [
      item("ability", "三级 塔灯", { id: 1, ref: "system:1/a/a3", changes: 3, last_chapter: 61 }), item("ability", "烧得稳", { id: 2, ref: "system:1/a/a3/h2", changes: 2, last_chapter: 63 }), item("ability", "闭气", { id: 3, ref: "system:2/w1", value: 7, unit: "分", changes: 2, last_chapter: 58 }),
      item("ability", "过目不忘的水路"), item("ability", "修船"),
      item("state", "左肩旧伤", { id: 4, good: false }), item("state", "夜里看得清", { id: 5, good: true, changes: 1, last_chapter: 40 }),
      item("resource", "灯油", { id: 6, ref: "entry:24", value: 40, unit: "升", status: "held", changes: 2, last_chapter: 62 }), item("resource", "旧航图", { id: 7, ref: "entry:26", status: "upgraded", changes: 1, last_chapter: 30 }), item("resource", "桐油", { ref: "entry:27", status: "used", changes: 1, last_chapter: 21 }),
    ],
    relations: [relation(1, 5, "欠着一笔治肩膀的油", 1, 61), relation(2, 2, "把他从水里捞起来的人，他嘴上不认的半个娘", 3, 60), relation(3, 3, "欠他一条命", 1, 60), relation(4, 7, "互相看不顺眼", 1, 42), relation(5, 4, "当自己妹妹看")],
    lines: [{ id: 1, name: "没送到的旧货", done: false, last_chapter: 63 }, { id: 2, name: "灯油的账", done: false, last_chapter: 62 }, { id: 3, name: "过潮节", done: true, last_chapter: 20 }],
  }),
  person(2, "罗姨", "main", "管着四条渡船三十年，谁掉队都不回头等的渡口主事", 12, { relations: [relation(6, 1, "嘴硬的孩子，迟早要把这渡口交给他")], items: [item("ability", "听水声")] }),
  person(3, "老秦", "main", "什么船都能修，就是不肯再掌舵的老船工", 12),
  person(4, "阿汀", "main", "听得见雾里的规矩、却记不住自己名字的小姑娘", 12),
  person(5, "黄大夫", "minor", "只收灯油、不问来历的随船大夫", 12),
  person(6, "小满", "minor", "总想换到前面那条船上去的少年", 12, { pending: true }),
  person(7, "贺川", "main", "灯塔会里管分油的人，笑着少给你一升", 13, { other_affiliations: [15] }),
  person(8, "盐婆", "minor", "盐田里最老的一个，记得没涨潮时的路", 14),
  person(9, "许三", "tool", "不挂靠任何渡口的散船", null),
];

export const CHAPTERS = Array.from({ length: 63 }, (_, i) => ({ id: 1000 + i + 1, number: i + 1, name: ["起雾", "分油", "船底的旧货", "三盏灯", "过潮节", "换缆", "白船来过", "灰石岛的井"][i % 8] }));
const at = (n) => ({ id: 1000 + n, number: n, name: CHAPTERS[n - 1].name, deleted: false });
const change = (target, track, n, to, more = {}) => ({ id: id(), target, track, chapter: n ? at(n) : null, to, ended: false, good: null, status: null, why: "", quote: "", pending: false, ...more });
const CHANGES = () => [
  change("person:1", "item:1", 0, "一级 提灯"), change("person:1", "item:1", 12, "二级 桅灯", { why: "替老秦守了一夜灯" }), change("person:1", "item:1", 40, "三级 塔灯", { why: "旧水塔的灯只剩他一个人守", quote: "灯芯跳了三下，没有灭。他这才发现自己已经站了一整夜。" }), change("person:1", "item:1", 61, "三级 塔灯", { why: "从昏睡里醒来，灯还亮着" }),
  change("person:1", "item:2", 0, "刚接手"), change("person:1", "item:2", 45, "烧得稳"), change("person:1", "item:2", 63, "烧得稳", { why: "连守三夜没有灭灯" }),
  change("person:1", "item:3", 0, "5"), change("person:1", "item:3", 33, "6"), change("person:1", "item:3", 58, "7"),
  change("person:1", "item:4", 0, "左肩旧伤", { good: false }), change("person:1", "item:5", 40, "夜里看得清", { good: true }),
  change("person:1", "item:6", 0, "20"), change("person:1", "item:6", 60, "55", { why: "分油" }), change("person:1", "item:6", 62, "40", { why: "换出去十五升", quote: "他把油桶放在路中间，退回去，等对面的人把东西摆好。" }),
  change("person:1", "text:identity", 0, "南渡口的摆渡人"), change("person:1", "text:identity", 61, "南渡口的摆渡人，欠着灯塔会的灯油"),
  change("person:1", "relation:1", 0, "不熟"), change("person:1", "relation:1", 61, "欠着一笔治肩膀的油"),
  change("person:1", "relation:2", 0, "渡口的主事"), change("person:1", "relation:2", 8, "怕她"), change("person:1", "relation:2", 31, "开始听她的", { why: "她替他担了一次保" }), change("person:1", "relation:2", 60, "把他从水里捞起来的人，他嘴上不认的半个娘", { quote: "罗姨什么也没说，把干衣服扔过来，转身去系缆。" }),
  change("person:1", "relation:3", 0, "搭过几次船"), change("person:1", "relation:3", 60, "欠他一条命"), change("person:1", "relation:4", 0, "没说过话"), change("person:1", "relation:4", 42, "互相看不顺眼"), change("person:1", "relation:5", 0, "当自己妹妹看"),
  change("entry:18", "one", 0, "一座中等大小的石头岛，住着四十来户人。"), change("entry:18", "one", 20, "南坡开始塌，搬走了一半人家。"), change("entry:18", "one", 51, "旧码头整个沉了。"), change("entry:18", "one", 60, "被潮水淹掉半边，只剩北坡还能住人。", { why: "换潮那一夜水没有退" }),
  change("person:2", "relation:6", 0, "嘴硬的孩子，迟早要把这渡口交给他"),
];

const REQUIREMENTS = () => ({ want: [{ id: 1, text: "每座岛都有自己的规矩" }, { id: 2, text: `${E(20, "市集船")}要热闹，写出吃的东西` }], no: [{ id: 3, text: "不要会说话的动物" }, { id: 4, text: "不要把雾解释清楚" }] });

const base = (more) => ({ title: "雾渡", tags: ["群岛求生", "守灯", "正剧"], has_written: true, last_chapter: 63, blueprint: { main: "t-sea", name: "群岛渡口", one: LIBRARY.templates[0].one, mix: {}, blend: null, clashes: [] }, requirements: REQUIREMENTS(), kinds: KINDS.map((k) => ({ ...k })), ...more });

export const normal = () => ({ world: base({ entries: ENTRIES(), systems: SYSTEMS(), people: PEOPLE() }), changes: CHANGES() });
export const unwritten = () => {
  const { world, changes } = normal();
  world.people.forEach((p) => [...p.items, ...p.relations, ...p.texts].forEach((x) => Object.assign(x, { changes: 0, last_chapter: 0 })));
  world.entries.forEach((e) => (e.changes = 0));
  return { world: { ...world, has_written: false, last_chapter: 0 }, changes: changes.filter((c) => !c.chapter) };
};
export const empty = () => ({ world: base({ tags: [], has_written: false, last_chapter: 0, blueprint: { main: null, name: "", one: "", mix: {}, blend: null, clashes: [] }, requirements: { want: [], no: [] }, entries: [], systems: [], people: [] }), changes: [] });

// 每一类 n 条，全在等他确认：AI 写的、AI 改过的轮着来，规矩、关联、角标都塞满。n 定密度（3 不分、8 中、30 小）
export function waiting(n) {
  const { world, changes } = normal();
  const more = (i) => ({ pending: true, revised: i % 2 === 1, relations: ["entry:12", "entry:13", "entry:14", "entry:16", "person:1"], later: "以后再说", changes: 21, when: "大潮以后第三十七年" });
  const one = (kind, i) => entry(kind, 1000 + n * 100 + KINDS.findIndex((k) => k.builtin === kind) * 50 + i, i % 3 ? `旧水塔${i}` : `名字很长很长的一座旧水塔，长到放不下${i}`, LONG, Array.from({ length: 4 }, (_, k) => `第 ${k + 1} 条：${LONG}`), more(i));
  world.entries = [...world.entries.filter((e) => e.kind_id === 4), ...KINDS.filter((k) => k.builtin !== "factions").flatMap((k) => Array.from({ length: n }, (_, i) => one(k.builtin, i)))];
  world.entries.forEach((e, i) => Object.assign(e, { pending: true, revised: i % 2 === 1 }));
  world.people.forEach((p, i) => Object.assign(p, { pending: true, revised: i % 2 === 1, one: LONG }));
  return { world, changes };
}

const LONG = "这一句话写得非常非常长，用来看看卡片里放不下的时候会不会伸到外面去，会不会把旁边的东西挤歪，会不会把按钮顶到看不见的地方，再写长一点，直到它无论如何也放不下为止";
// 每样都很多、名字和说明都很长
export function crowded() {
  const { world, changes } = normal();
  const longName = (n) => `名字特别长的第 ${n} 个东西${"啊".repeat(18)}`;
  for (let i = 0; i < 30; i++) world.entries.push(entry("things", 300 + i, i % 3 ? `零碎${i + 1}` : longName(i + 1), i % 2 ? LONG : "一件小东西。", [LONG, "第二条", "第三条", "第四条", "第五条"]));
  for (let i = 0; i < 4; i++) world.entries.push(entry("places", 340 + i, longName(i), LONG, [LONG, LONG, LONG, LONG], { relations: ["entry:1", "entry:2", "entry:3", "entry:17", "person:1"], later: LONG, changes: 21, clash: i === 0 ? LONG : "" }));
  world.kinds.push({ id: 10, builtin: "", name: "歌谣、暗语和船上的骂人话", look: "slip", initial: "歌", lead: "写对话时用。" }, { id: 11, builtin: "", name: "空着的一类", look: "thing", initial: "空", lead: "还没想好。" });
  const hero = world.people[0];
  hero.name = "沈渡";
  hero.other_affiliations = [13, 14, 15, 16];
  hero.affiliation_changes = 1;
  hero.tags = ["嘴硬", "守信", "怕欠人情", "认路", "护短", "不信传说", "睡得浅", LONG.slice(0, 30)];
  hero.items.push(...Array.from({ length: 12 }, (_, i) => item("ability", "闭气", { ref: "system:2/w1", value: i, unit: "分", changes: i })));
  hero.items.push(...Array.from({ length: 20 }, (_, i) => item("resource", "零碎", { ref: "entry:" + (300 + i), value: i % 2 ? i * 3 : null, unit: "件", status: ["held", "selling", "upgraded", "used"][i % 4], changes: i % 5, last_chapter: i })));
  hero.items.push(item("state", LONG.slice(0, 40), { good: false, changes: 2 }), item("state", "被灯塔会记了名字", { good: false, changes: 1 }));
  hero.texts[0].text = LONG + "。" + LONG + "。";
  hero.lines = Array.from({ length: 12 }, (_, i) => ({ id: i + 1, name: i % 4 ? `第 ${i + 1} 条线` : LONG.slice(0, 40), done: i > 8, last_chapter: i * 4 }));
  for (let i = 0; i < 30; i++) {
    world.people.push(person(400 + i, i % 5 ? `船工${i + 1}` : longName(i), ["main", "minor", "tool"][i % 3], i % 2 ? LONG : "跑短线的。", 12));
    hero.relations.push(relation(500 + i, 400 + i, i % 3 ? "点头之交" : LONG, i % 4, i));
  }
  changes.push(change("person:1", "item:1", 63, "四级 海灯", { pending: true, why: "灯在海面上亮起来，方圆十里没有雾", quote: "那盏灯浮在水上，没有人托着它。" }));
  hero.items[0].proposal = { id: changes.at(-1).id, to: "四级 海灯" };
  for (let i = 1; i <= 20; i++) changes.push(change("person:1", "item:6", i * 3, String(100 - i), { why: i % 3 ? "" : LONG }));
  return { world, changes };
}
