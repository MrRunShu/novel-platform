// 演示页用的假的一卷。故事是现编的。形状和施工记录里给后端的清单一致；步的形状和底座 RouteMap 的一样。
export const LINES = [
  { id: "l1", name: "旧货线", color: "#A9713F", intro: "船底那件三年没送出去的旧货，到底要交给谁。", seeds: [{ id: "s1", plantStepId: "c1-3", plantText: "箱子上的绳结是死人才打的那种", closeStepId: "c2-3", closeText: "收件人认出了绳结" }] },
  { id: "l2", name: "灯油线", color: "#4E8C84", intro: "欠灯塔会的灯油怎么还。", seeds: [] },
];
// [变故, 短句, 选择, 短句, 达成, 结果, 好坏, 新情况, 线, 没选的几条]
const T = [
  ["灯塔会上门催油，限三天还清", "灯塔会上门，限三天还油", "答应跑一趟没人肯跑的远线抵账", "跑远线抵账", true, "账先记下了", null, "", "l2", 2],
  ["半路起雾，前面多出一座没见过的渡口", "起雾了，多出一座渡口", "熄了桨灯，贴着旧缆绳慢慢走", "贴着缆绳走", true, "从雾里穿过去了", "bad", "船底被刮开一道口子", null, 1],
  ["修船时发现那只旧箱子受潮裂开了", "旧箱子，裂开了", "拆开看一眼里面是什么", "拆开看看", false, "只看见一封空信", null, "", "l1", 3],
  ["", "", "把船先靠到灰石岛补缝", "靠岸补船", true, "补好了", null, "", null, 0],
  ["岛上的老人说，这收件人九年前就死了", "收件人，九年前就死了", "决定还是把东西送到坟前", "送到坟前去", true, "找到了那座坟", "good", "坟前有人刚放过花", "l1", 2],
];
const step = (id, row, i, written, stageId, first) => ({
  id, stageId, event: row[0], eventShort: row[1], choice: row[2], choiceShort: row[3], options: Array.from({ length: row[9] }, (_, k) => `另一个办法 ${k + 1}`),
  result: { ok: row[4], text: row[5], tone: row[6], extra: row[7] }, lineId: row[8], extraLineIds: [], lineBy: "ai", written, chapters: first ? `第 ${first + i} 章` : "", unconfirmed: false, pending: false, refs: [],
});
// done：写完几步；first：第一章是全书第几章
function card(n, name, premise, count, { first = 0, done = 0, total = count, split = 2 } = {}) {
  const id = "c" + n;
  const stages = count ? [{ id: id + "-a", name: "上路之前", intro: "把船修好、把账说清" }, { id: id + "-b", name: "雾里那一段", intro: "从旧缆绳绕过多出来的渡口" }] : [];
  const steps = Array.from({ length: count }, (_, i) => step(`${id}-${i + 1}`, T[(i + n - 1) % T.length], i, i < done, i < split ? id + "-a" : id + "-b", first));
  return { id, name, label: name || `故事${"一二三四五六七八九"[n - 1] || n}`, name_by: "ai", premise, chapters: count ? { first, last: first + total - 1, done: Math.min(done, total), total } : null, stages, steps };
}
const base = (more) => ({ id: "v1", name: "没有收件人的箱子", label: "第 1 卷", premise: { text: "灯塔会来催油，沈渡接下一趟没人肯跑的远线抵账。船底那件三年没送出去的旧货，正好也在这条线上。", by: "user" }, ending: { text: "旧货送到了该收的人手里，灯油的账也清了。", by: "ai" }, opening: "欠灯塔会的四十升灯油到期了。", can_demote: false, lines: LINES, cells: {}, ...more });

export const VOLUMES = {
  volume: () => base({ cards: [
    card(1, "三天还清的灯油", "答应跑一趟没人肯跑的远线。", 5, { first: 35, done: 5 }), card(2, "雾里多出来的渡口", "穿过雾区，把旧货送到灰石岛。", 4, { first: 40, done: 2, total: 4 }),
    card(3, "坟前的花", "有人比他先到了坟前，他要弄清那是谁。", 0), card(4, "", "灯塔会反悔，不认那笔抵掉的油账，要他把船押下来。", 0),
  ] }),
  "volume-many": () => base({ cards: [
    ...Array.from({ length: 5 }, (_, i) => card(i + 1, ["三天还清的灯油", "雾里多出来的渡口", "坟前的花", "押船", "两盏灯"][i], "这一张讲一件具体的事。", 4 + (i % 3), { first: 35 + i * 5, done: 9 })),
    card(6, "名字特别特别特别特别特别特别长的一张故事卡用来看放不放得下", "这一句梗概也写得特别特别长，用来看两行以后会不会截断，会不会把整排卡片都撑高，再长一点看看。", 5, { first: 62, done: 2, total: 34 }),
    card(7, "没有结果的一张", "这一张推演完了还没写。", 4, { first: 96 }), card(8, "", "还没推演，也没起名。", 0), card(9, "夹在最后的", "还没推演。", 0),
  ] }),
  // 没推演的卡夹在中间；有一步没有变故；最后一步还没选
  "volume-gap": () => {
    const v = base({ cards: [card(1, "三天还清的灯油", "跑远线抵账。", 4, { first: 35, done: 4 }), card(2, "夹在中间没推演的", "这张要画在图上。", 0), card(3, "坟前的花", "弄清是谁放的花。", 3, { first: 39, done: 0 })] });
    Object.assign(v.cards[2].steps[2], { choice: "", choiceShort: "", result: null });
    v.cards[2].chapters = null;
    return v;
  },
  "volume-one": () => base({ name: "", can_demote: true, ending: { text: "", by: null }, cards: [card(1, "三天还清的灯油", "跑远线抵账。", 5, { first: 35, done: 3 })] }),
  "volume-done": () => base({ cards: [card(1, "三天还清的灯油", "跑远线抵账。", 5, { first: 35, done: 5 }), card(2, "坟前的花", "弄清是谁放的花。", 4, { first: 40, done: 4 })] }),
  "volume-blank": () => base({ cards: [card(1, "三天还清的灯油", "跑远线抵账。", 0), card(2, "", "弄清是谁放的花。", 0)] }),
  "volume-empty": () => base({ name: "", ending: { text: "", by: null }, cards: [] }),
};
