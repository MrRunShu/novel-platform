// 演示页用的假模板库。大类、名字、简介都是为测试现编的；形状见 frontend/js/worldtemplates/library.js。
const PARTS = {
  premise: ["潮水之年", "灯与雾", "空屋"], threats: ["冷渡口", "跟船的影子", "潮鬼"], rules: ["灯灭必雾", "夜里不过桥"], factions: ["灯塔会", "渡口人家", "市集船"],
  places: ["南渡口", "老灯塔", "沉岛"], things: ["灯油", "旧海图", "干粮"], daily: ["开灯钟", "换粮日"], secrets: ["灯是谁点的", "第一座岛"], history: ["断灯那一夜", "大退潮"], systems: ["守灯", "行船"],
};
// 每份的数目和名字错开一点，好认出是哪一份的
const partsOf = (name, k) => Object.fromEntries(Object.entries(PARTS).map(([key, names]) => [key, { n: names.length + (k % 3), names: names.map((x) => `${name[0]}·${x}`) }]));
const template = (id, name, groups, one, [world, hero, power, appeal, differs], more = {}) => ({ id, name, initial: name[0], groups, one, aliases: [], about: { world, hero, power, appeal, differs }, parts: partsOf(name, id.length), ...more });
const about = (name, near) => [`${name}里有一套自己的规矩，外来的人要花很久才弄得明白。`, "刚到这里、没有依靠的普通人。", "靠一件一件做成的事慢慢往上走，每一步都有代价。", "看他怎么在规矩里找到自己的位置。", `比${near}更看重人和人之间的往来，输赢不靠力气。`];

export const LIBRARY = {
  groups: [
    { id: "sea", name: "水上", lead: "以船和岛为主的世界。差别在水是朋友还是敌人，人聚在一起还是各走各的。" },
    { id: "road", name: "行路", lead: "一直在路上的世界。差别在为什么走、和谁一起走。" },
    { id: "land", name: "经营", lead: "从一小块地方做起。差别在守住它靠人还是靠规矩。" },
    { id: "void", name: "还没有模板的一类", lead: "这一类不该出现。" },
    { id: "town", name: "城里的怪事", lead: "怪事藏在日常里。差别在有没有人管、管的人可不可信。" },
    { id: "own", name: "我的模板", lead: "你自己存下来的世界，下一本书可以直接用。" },
  ],
  templates: [
    template("t-sea", "群岛渡口", ["sea"], "陆地被淹以后，靠船来往的一座座小岛。", ["海水涨上来以后没有再退，剩下的山顶成了岛；每座岛只出一两样东西，缺的都靠船换。", "渡口上的摆渡人、守灯人，或者刚被船捎来的外乡人。", "守灯、行船都是手艺，一级一级学；灯守得越久，照得越远。", "岛与岛之间的人情往来，雾里的怪事，和一盏一盏点起来的灯。", "和漂流船队不同：人守着岛，船只是来往的路；岛上的规矩比风浪更难对付。"], { aliases: ["海岛求生"] }),
    template("t-fleet", "漂流船队", ["sea", "road"], "没有岸可以停，几十条船连在一起往前漂。", ["海面上没有陆地，几十条船用缆绳连成一座会动的镇子，靠打捞和交换过活。", "船队里最小那条船上的人，说话没有分量。", "谁能修船、认星、找到干净的水，谁就往船队中间挪一格。", "分水分粮的规矩、换位置的机会，还有前面到底有没有岸。", "和群岛渡口不同：没有家可以守，所有人在一条船队里，谁也离不开谁。"], { aliases: ["海上流浪"] }),
    template("t-deep", "深水之下", ["sea"], "人搬到了海底，抬头看见的是船底。", about("海底的城", "群岛渡口")),
    template("t-sword", "剑与旅店", ["road"], "一条商路、一间旅店，来来往往的冒险者。", ["一条贯通南北的商路，沿路的旅店比城堡还有名；冒险者靠接活过日子。", "继承了一间旅店的人，或者付不起房钱的新手冒险者。", "手艺和名声一起涨：接的活越难，旅店墙上的名牌挂得越高。", "每个客人带来一段故事，旅店一点点变得热闹。", "和长路车队不同：人是停下来的，故事自己走进门。"]),
    template("t-lane", "长路车队", ["road"], "一队大车走在没有尽头的路上，停下来就会掉队。", about("车队", "剑与旅店")),
    template("t-post", "最后的邮差", ["road"], "城镇之间断了联系，只剩送信的人还在走。", about("邮路", "长路车队")),
    template("t-lord", "山谷领主", ["land"], "从一块没人要的山谷开始，修路、招人、过冬。", ["群山之间的一块荒谷，名义上属于一位小领主，实际上谁也不想要。", "被打发到这里来的人，身边只有几个跟班。", "看的是山谷：多一座磨坊、多一条路，能做的事就多一样。", "一年一年把荒地变成镇子，熬过第一个冬天。", "和边城总管不同：什么都没有，从头开始，敌人主要是天气。"]),
    template("t-fort", "边城总管", ["land"], "接手一座欠着债的边城，城外有三伙人等着看它倒。", about("边城", "山谷领主")),
    template("t-night", "夜班管理处", ["town"], "有一个机构专管夜里的怪事，新来的只能值夜班。", about("管理处", "巷子里的旧货店")),
    template("t-shop", "巷子里的旧货店", ["town", "land"], "店里的每件旧货都有来历，有的来历还没有结束。", about("旧货店", "夜班管理处")),
  ],
};

export const OWN_TEMPLATE = template("mine-1", "雾港", ["own"], "从上一本书《雾港》存下来的世界。", [], { about: {} });
export const withOwn = () => ({ ...LIBRARY, templates: [...LIBRARY.templates, OWN_TEMPLATE] });
export const noTemplates = () => ({ ...LIBRARY, templates: [] });
// 大类十几个、模板几十份、名字和简介都很长
export function manyTemplates() {
  const LONG = "这一段写得特别长，用来看看放不下的时候会不会伸到外面去，会不会把旁边的按钮挤到看不见的地方，再写长一点，直到它无论如何也放不下为止。";
  const groups = Array.from({ length: 16 }, (_, i) => ({ id: "g" + i, name: i % 5 === 3 ? `名字特别特别长的一个大类它的名字写了整整一行还没有写完${i}` : `大类${i + 1}`, lead: i % 2 ? LONG : "这几份差别不大。" }));
  const templates = Array.from({ length: 80 }, (_, i) =>
    template("m" + i, i % 7 === 2 ? `名字特别特别长的一份模板它的名字写了整整一行还没有写完${i}` : `模板${i + 1}`, [...new Set(["g" + (i % 16), "g" + ((i * 3) % 16)])], i % 3 ? LONG : "很短。", [LONG, LONG, "短。", LONG, LONG + LONG]));
  return { groups, templates: [...LIBRARY.templates.map((t) => ({ ...t, groups: ["g0"] })), ...templates] };
}
