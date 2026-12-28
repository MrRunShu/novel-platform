// 演示页用的写死的数据。不进正式软件。形状和各组件 props 注释里写的一样。

export const LINES = [
  { id: "l1", name: "魔王军线", color: "#A9713F", intro: "魔王军干部一个个找上门，和真被迫正面应付。", seeds: [
    { id: "s1", plantStepId: "r3", plantText: "巨蛙肚子里有一枚刻着魔王军纹章的戒指", closeStepId: "r11", closeText: "戒指的主人找上门来" },
    { id: "s2", plantStepId: "r6", plantText: "公会告示板上有一张没人敢接的悬赏", closeStepId: "", closeText: "" },
  ] },
  { id: "l2", name: "欠债线", color: "#4E8C84", intro: "三亿的债越滚越多。", seeds: [] },
  { id: "l3", name: "御剑线", color: "#8A8A35", intro: "御剑响夜和他的魔剑。", seeds: [] },
  { id: "l4", name: "阿克娅的信徒", color: "#B5935A", intro: "阿克西斯教团闻讯而来。", seeds: [] },
  { id: "l5", name: "惠惠的爆裂魔法", color: "#6B4A35", intro: "每天一发，雷打不动。", seeds: [] },
];

export const MANY_LINES = Array.from({ length: 40 }, (_, i) => ({
  id: "m" + i,
  name: ["边境走私", "王都疑云", "旧友重逢", "失落的神器", "商会倾轧"][i % 5] + (i + 1),
  color: ["#A9713F", "#4E8C84", "#8A8A35", "#6B4A35", "#B5935A", "#8FA39B", "#3F6B73", "#7A8F4E", "#C08A6A", "#A39A6B"][i % 10],
  intro: "一条用来测试的线，第 " + (i + 1) + " 条。",
  seeds: [],
}));

const NO = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩", "⑪", "⑫"];
const EVENTS = [
  "登记费交不起，被公会拒之门外", "巨蛙来袭，阿克娅被吞", "讨伐报酬被扣光", "惠惠放完爆裂魔法倒地不起", "达克妮丝自己往怪堆里冲",
  "公会催债，限三天还清", "魔王军干部出现在城外", "队友集体罢工", "旅店涨价", "御剑响夜上门挑战",
  "领主发来传票", "A long English event name appears", "冬将军现身", "阿克娅把湖水净化成了白开水", "讨伐令下来了，没有人接",
];
const CHOICES = ["去工地打工攒钱", "硬着头皮接讨伐", "找公会小姐求情", "偷学一个技能", "先睡一觉再说", "把队友推出去挡", "连夜跑路", "当场认怂"];
const RESULTS = ["攒够了登记费", "勉强赢了一场", "被当场拒绝", "学会了偷窃", "什么也没解决", "队友受了伤", "被抓了回来", "对方居然信了"];
const EXTRAS = ["认识了工头", "欠下新的债", "得罪了领主", "拿到一枚戒指"];

// 小的可复现随机数：同一个种子每次生成同一份数据，截图和测试才稳
function seeded(seed) {
  let s = seed;
  return () => (s = (s * 1103515245 + 12345) % 2147483648) / 2147483648;
}

// 生成 n 步、分成几张阶段卡的示例。opts：{ noEventEvery, pendingLast, writtenUpTo, lines, perZone }
export function makeRoute(n, opts = {}) {
  const rnd = seeded(n * 7 + 3);
  const lines = opts.lines || LINES;
  const perZone = opts.perZone || Math.max(3, Math.ceil(n / Math.min(12, Math.max(2, Math.round(n / 5)))));
  const zoneCount = Math.max(1, Math.ceil(n / perZone));
  const zones = Array.from({ length: zoneCount }, (_, k) => ({
    id: "z" + (k + 1),
    no: NO[k] || String(k + 1),
    name: ["初到异世界", "组队", "想躺平", "魔王军干部", "还债", "王都之行", "温泉乡", "祭典", "雪山", "归途", "新的委托", "决战前夜"][k % 12] + (k >= 12 ? k + 1 : ""),
    premise: "",
  }));
  const steps = Array.from({ length: n }, (_, i) => {
    const ok = rnd() < 0.55;
    const toned = rnd() < 0.35;
    const tone = toned ? (rnd() < 0.5 ? "good" : "bad") : null;
    const noEvent = opts.noEventEvery ? (i + 1) % opts.noEventEvery === 0 : false;
    const written = opts.writtenUpTo == null ? null : i < opts.writtenUpTo;
    const pick = (list) => list[Math.floor(rnd() * list.length)];
    return {
      id: "r" + (i + 1),
      stageId: zones[Math.min(zoneCount - 1, Math.floor(i / perZone))].id,
      event: noEvent ? "" : EVENTS[i % EVENTS.length],
      choice: pick(CHOICES),
      options: Array.from({ length: Math.floor(rnd() * 4) }, () => pick(CHOICES)),
      result: { ok, text: pick(RESULTS), tone, extra: tone ? pick(EXTRAS) : "" },
      lineId: rnd() < 0.6 ? lines[Math.floor(rnd() * Math.min(lines.length, 5))].id : "",
      extraLineIds: [],
      lineBy: "ai",
      written,
      chapters: written ? `第 ${i + 1} 章` : "",
      refs: [],
    };
  });
  if (opts.pendingLast && n) {
    Object.assign(steps[n - 1], { pending: true, choice: "", result: null, options: ["跳进湖里捞阿克娅", "回镇上搬救兵", "假装没看见"], unconfirmed: true });
  }
  return { steps, zones };
}

// 15 步：把几种记号都摆上
export function showcaseRoute() {
  const { steps, zones } = makeRoute(15, { writtenUpTo: 6, perZone: 4 });
  Object.assign(steps[2], { refs: [{ id: "e1", head: "道具", name: "魔王军戒指" }], lineId: "l1" });
  Object.assign(steps[5], { lineId: "l1", extraLineIds: ["l2"] });
  Object.assign(steps[7], { mark: "natural" });
  Object.assign(steps[8], { badge: "changed", unconfirmed: true });
  Object.assign(steps[9], { mark: "affected", unconfirmed: true });
  Object.assign(steps[10], { unapproved: true, lineId: "l1", badge: "ai", unconfirmed: true });
  Object.assign(steps[12], { badge: "mine" });
  zones[2].rewritePending = true;
  return { steps, zones };
}

// AI 正在推：最后一步刚有变故，还在想选项
export function thinkingRoute() {
  const { steps, zones } = makeRoute(5, { perZone: 3 });
  steps.forEach((s) => (s.unconfirmed = true));
  Object.assign(steps[4], { thinking: true, choice: "", result: null, options: [] });
  return { steps, zones };
}

// 卷纲页：一卷里几张故事卡，中间夹着一张还没推演的，末尾两张也没推
export function volumeRoute() {
  const { steps } = makeRoute(9, { writtenUpTo: 4, perZone: 5 });
  const zones = [
    { id: "c1", no: "①", name: "欠债三亿的冒险者", premise: "" },
    { id: "c2", no: "②", name: "", premise: "和真想躺平，但债主不答应。这张卡还没有起名，也还没有推演。" },
    { id: "c3", no: "③", name: "魔王军干部来了", premise: "" },
    { id: "c4", no: "④", name: "王都之行", premise: "领主的传票把一行人带到王都。" },
    { id: "c5", no: "⑤", name: "一张名字特别特别特别特别特别特别特别特别特别特别长的故事卡", premise: "名字很长，梗概也很长。".repeat(12) },
  ];
  steps.forEach((s, i) => Object.assign(s, { stageId: i < 5 ? "c1" : "c3", no: i < 5 ? i + 1 : i - 4 })); // 步号写卡内第几步
  return { steps, zones };
}

export const TREE = [
  { type: "card", id: "k1", name: "欠债三亿的冒险者", premise: "", ai_named: false, state: "done", running: false, waiting: 0 },
  { type: "volume", id: "v1", name: "第一卷 这个冒险者有点穷", premise: "", ai_named: false, state: "half", waiting: 0, children: [
    { type: "card", id: "k2", name: "魔王军干部来了", premise: "", ai_named: true, state: "half", running: false, waiting: 3 },
    { type: "card", id: "k3", name: "", premise: "和真想躺平，但债主不答应，一路追到了温泉乡", ai_named: false, state: "none", running: true, waiting: 0 },
    { type: "card", id: "k4", name: "一张名字特别特别特别特别特别长的故事卡", premise: "", ai_named: true, state: "none", running: false, waiting: 12 },
  ] },
  { type: "card", id: "k5", name: "魔王军干部来了", premise: "同名的另一张卡", ai_named: false, state: "none", running: false, waiting: 0 },
  { type: "volume", id: "v2", name: "", premise: "第二卷还没有起名", ai_named: false, state: "none", waiting: 0, children: [] },
];

export const LONG_TREE = [
  ...TREE,
  ...Array.from({ length: 30 }, (_, i) => ({ type: "card", id: "x" + i, name: "第 " + (i + 1) + " 张用来撑长的故事卡", premise: "", ai_named: false, state: i % 3 ? "none" : "done", running: false, waiting: 0 })),
];

export const BOOKS = [
  { id: "b1", name: "为美好的世界献上祝福", sub: "" },
  { id: "b2", name: "领主的日常", sub: "昨天 21:40" },
  { id: "b3", name: "", sub: "11 月 17 日" },
  { id: "b4", name: "一本书名特别特别特别特别特别特别特别长的小说", sub: "3 天前" },
];

const model = (name, context, efforts = [], own = false) => ({ name, own, context, efforts, built_in: !own, in_use: false, gone: false, unchecked: false });
const provider = (id, label, extra = {}) => ({ id, label, needs_key: true, default_url: "https://example.invalid/v1", base_url: "", missing_package: "", connected: false, has_key: false, key_tail: "", models: [], ...extra });

// own：单独设过的任务，{ 任务: [服务商, 模型, 强度] }；没设过的跟着默认模型，强度也跟
function settingsWith(providers, defaultModel, own = {}) {
  const using = (p, m, effort = "") => {
    const prov = providers.find((x) => x.id === p);
    const mod = prov?.models.find((x) => x.name === m);
    if (!mod) return null;
    return { provider: p, provider_label: prov.label, model: m, effort, efforts: mod.efforts, context: mod.context, compact_at: mod.context ? Math.round(mod.context * 0.8) : null, recommended_percent: mod.context ? 80 : null };
  };
  const base = defaultModel ? using(...defaultModel) : null;
  const chosen = ([provider, model, effort = ""] = ["", ""]) => ({ provider, model, effort });
  const task = (id) => ({ chosen: chosen(own[id]), using: own[id] ? using(...own[id]) : base, problem: "" });
  const uses = (p, m) => [defaultModel, ...Object.values(own)].some((x) => x?.[0] === p.id && x[1] === m.name);
  return {
    providers: providers.map((p) => ({ ...p, models: p.models.map((m) => ({ ...m, in_use: uses(p, m) })) })),
    default: { chosen: chosen(defaultModel || undefined), using: base, problem: "" },
    tasks: Object.fromEntries(["chat", "world", "plot", "review", "writing", "after_chapter"].map((id) => [id, task(id)])),
    compact_at: null,
  };
}

const ALL = (over = {}) => [
  provider("deepseek", "DeepSeek", over.deepseek),
  provider("claude", "Claude", over.claude),
  provider("openai", "OpenAI", over.openai),
  provider("google", "Google Gemini", over.google),
  provider("qwen", "通义千问", over.qwen),
  provider("kimi", "Kimi", over.kimi),
  provider("zhipu", "智谱", over.zhipu),
  provider("openrouter", "OpenRouter", over.openrouter),
  provider("local", "本地模型", { needs_key: false, default_url: "http://localhost:11434/v1", ...over.local }),
  provider("custom", "自定义", { default_url: "", ...over.custom }),
];

const MANY_MODELS = Array.from({ length: 108 }, (_, i) => model(["openai", "google", "meta", "mistral"][i % 4] + "/demo-model-" + (i + 1), 128000)).map((m) => ({ ...m, built_in: false }));

export const SETTINGS_CASES = {
  // 一家都没连
  none: settingsWith(ALL({ claude: { missing_package: "langchain-anthropic" } }), null),
  // 只连了一家、只有一个模型：模型分配锁住
  one: settingsWith(ALL({ deepseek: { connected: true, has_key: true, key_tail: "3f9a", models: [model("deepseek-chat", 128000)] } }), ["deepseek", "deepseek-chat"]),
  // 连了几家：有思考强度的、模型很多的、没有模型列表的、自己加的模型
  full: settingsWith(
    ALL({
      deepseek: { connected: true, has_key: true, key_tail: "3f9a", models: [model("deepseek-chat", 128000), model("deepseek-reasoner", 128000), { ...model("deepseek-coder", 128000), gone: true }] },
      google: { connected: true, has_key: true, key_tail: "", models: [model("gemini-3.6-flash", 1048576, ["low", "medium", "high"]), model("gemini-3.6-pro", 1048576, ["low", "high"])] },
      openrouter: { connected: true, has_key: true, key_tail: "9c21", models: MANY_MODELS },
      local: { connected: true, base_url: "http://localhost:11434/v1", models: [] },
      custom: { connected: true, has_key: true, key_tail: "ab12", base_url: "https://llm.example.invalid/v1", models: [model("my-finetune-with-a-very-long-model-name-v2", null, [], true), model("my-small", 32000, [], true)] },
    }),
    ["google", "gemini-3.6-flash", "medium"],
    { chat: ["google", "gemini-3.6-pro", "high"], writing: ["deepseek", "deepseek-chat"] },
  ),
};
// 默认模型不支持思考强度，「对话」单独选了支持的
SETTINGS_CASES.plain = settingsWith(SETTINGS_CASES.full.providers, ["deepseek", "deepseek-reasoner"], { chat: ["google", "gemini-3.6-pro"] });
// 对话也用默认模型，只跟着它的强度
export const SETTINGS_FOLLOWING = settingsWith(SETTINGS_CASES.full.providers, ["google", "gemini-3.6-flash", "medium"]);
// 对话用的模型不知道上下文长度
// 存储页的三种样子，借用上面三个名字：full 选好了、问书要不要带走；one 启动时指定了位置；none 找不到文件夹、又弹不出窗口
const NO_CHANGE = { busy: "", paste: false, target: null, error: "", done: null };
const DEEP = "D:\\我的小说\\" + "名字特别长的文件夹\\".repeat(8) + "novels";
export const STORAGE_CASES = {
  full: { storage: { dir: DEEP, problem: "" }, change: { ...NO_CHANGE, target: { dir: DEEP + "\\新的", books: 12 } } },
  one: { storage: { dir: "D:\\我的小说\\novels", problem: "" }, change: { ...NO_CHANGE, done: { dir: "D:\\我的小说\\novels", old: DEEP, copied: true, books: 3 } } },
  none: { storage: { dir: "E:\\小说", problem: `找不到放书的文件夹：${DEEP}。` }, change: { ...NO_CHANGE, paste: true, error: "这是某一本书的文件夹，请选它外面的那一层。" } },
};

STORAGE_CASES.plain = STORAGE_CASES.one;

export const SETTINGS_NO_CONTEXT = settingsWith(SETTINGS_CASES.full.providers, ["google", "gemini-3.6-flash"], { chat: ["custom", "my-finetune-with-a-very-long-model-name-v2"] });

export const SKILL_SHELF = { data: { skills: [], categories: [], builtin_categories: ["通用"], recommended: [], sorting: [] }, error: "", load() {} };
