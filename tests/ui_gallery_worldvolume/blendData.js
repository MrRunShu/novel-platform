// 演示页用的假融合方案。内容是为测试现编的；形状见 frontend/js/worldtemplates/blend.js 和接线对照 0.8。
const NAMES = { premise: "世界前提", threats: "威胁", rules: "规则", systems: "力量体系", factions: "势力与种族", places: "地点", things: "物品与资源", daily: "日常与社会运转", secrets: "秘密与留白", history: "历史" };
const item = (name, text) => ({ name, text });

// 主是群岛渡口：岛上的人不再只守着渡口，找一座岛一年一年建起来
const WRITTEN = {
  premise: { main: "海水没有退；灯灭就起雾", aid: "一块没人要的地，一年一年建起来", items: [item("能长大的岛", "把沉船和石头填进浅滩，岛就能一点点变大；填出来的地要守过一个冬天才算数。"), item("灯照到哪，地就到哪", "雾进不了灯照着的地方，新填的地要先立灯。")] },
  systems: { main: "守灯：人的本事（不动）", aid: "领地：地盘的本事", what: "人的本事不动，另加一路：岛也有自己的等级。", items: [], ladder: { name: "建岛", steps: [item("礁石", "一盏灯、一条船，涨潮时只剩站脚的地方。"), item("棚屋岛", "有了淡水缸和第一间不漏雨的屋子。"), item("灯港", "过路的船肯拿东西来换一夜安稳。"), item("连岛", "桥把几座岛连起来，灯一盏接一盏。")] } },
  places: { main: "渡口、灯塔、沉岛", aid: "山谷、磨坊、过冬的仓", items: [item("无名礁", "主角落脚的地方，海图上只有一个点。"), item("旧船坟", "半天水路外的资源点，雾散时才进得去。")] },
  daily: { main: "", aid: "", what: "一天只有退潮的两个时辰能填滩，人人都听钟声；入冬前把灯油、干粮、柴火数一遍，不够就出海换。", items: [] },
};

export function makePlan(main, aids, say, notes) {
  const parts = Object.entries(NAMES).map(([part, name]) => {
    const w = aids.length ? WRITTEN[part] : part === "premise" ? WRITTEN.premise : null;
    const from = w ? "both" : "main";
    return { part, name, from, auto: from, gives: w ? { [main.id]: w.main, ...Object.fromEntries(aids.map((t) => [t.id, w.aid])) } : {}, what: w?.what || "", items: w?.items || [], ladder: w?.ladder || null };
  });
  const said = notes.length ? `又照你补的「${notes.at(-1)}」调了一遍。` : "";
  return {
    world: `海水没有退，雾还是夜夜从水里长出来。主角没有去投奔哪座大岛，而是在一块无名礁石上立了一盏灯，靠退潮的两个时辰填滩、修屋、招人，把礁石一年一年建成能过冬的岛。灯油仍然最金贵，只是现在每多一寸地，就要多点一盏灯。${said}`,
    bone: `靠船来往、守灯、怕雾，照「${main.name}」。`,
    gives: Object.fromEntries(aids.map((t, i) => [t.id, ["平时忙什么、地盘怎么一级一级变大。", "夜里来的东西有人管，管的人不一定可信。"][i % 2]])),
    parts, clashes: CLASHES().map((c) => c.text),
  };
}

export const CLASHES = () => [
  { id: "c1", text: "「岛只会越来越小」是这本书的世界前提，但方案里岛能填大。", options: [{ key: "a", text: "改成「不填就会变小，填得快才守得住」" }, { key: "b", text: "保留原样：填出来的地迟早也会沉" }], answer: "" },
  { id: "c2", text: "「不要把雾解释清楚」是你写在「我的要求」里的，新岛的灯为什么挡得住雾要不要讲？", options: [{ key: "a", text: "不讲，只写挡得住" }, { key: "b", text: "把这条要求删掉" }], answer: "" },
];
