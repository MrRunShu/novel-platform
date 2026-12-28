// frontend/js/route/stageStory.js、stageLayout.js：故事卡页剧情路线图的排布。node --test 直接跑。
import assert from "node:assert/strict";
import { test } from "node:test";
import { ALL, asideText, layoutLow, layoutStageRoute, opening, panToSee, segmentOf, segmentsOf } from "../../frontend/js/route/stageLayout.js";
import { textWidth } from "../../frontend/js/route/textWidth.js";
import { chaptersOnLine, legendOf, lineStory, storyOf } from "../../frontend/js/route/stageStory.js";

const FRAME = { width: 1094, height: 365 };
const stage = (n, over = {}) => ({ id: "s" + n, n, name: "阶段" + n, goal: "目标", situation: "", pace: "平稳", ending: "收尾", before: "", after: "", ended: false, refs: [], turns: [], ...over });
const step = (id, over = {}) => ({ id, event: "", event_short: "", choice: "", options: [], result: "", situation: "", line_id: null, kinds: [], viewpoint: "", aside: false, turning: false, advance: false, uses: [], new: [], plants: [], closes: [], recalls: [], ...over });

// rows：[第几张阶段卡, 主要的点有什么不同, 插曲们, 状态]
function routeOf(rows, stages) {
  const steps = [];
  const chapters = rows.map(([s, main, asides = [], status = "done"], i) => {
    const own = main ? [step("p" + (i + 1), { event: `第${i + 1}件事。`, ...main }), ...asides.map((q, k) => step(`a${i + 1}-${k}`, { aside: true, event: "插曲", kinds: ["日常"], ...q }))] : [];
    steps.push(...own);
    return { id: "c" + (i + 1), no: i + 1, title: `章${i + 1}`, status, stage_id: "s" + s, step_ids: own.map((x) => x.id), people: [] };
  });
  return { stages, steps, chapters, names: {}, last_seen: {} };
}
const many = (n, perStage) => routeOf(Array.from({ length: n }, (_, i) => [Math.floor(i / perStage) + 1, { advance: i % 3 === 0 }]), Array.from({ length: Math.ceil(n / perStage) }, (_, i) => stage(i + 1, { ended: (i + 1) * perStage < n })));
const finite = (map) => JSON.stringify(map, (_, v) => (typeof v === "number" && !Number.isFinite(v) ? "坏数" : v)).includes("坏数") === false;

test("一张阶段卡都没有：只有起点，不报错", () => {
  const map = layoutStageRoute(storyOf(routeOf([], [])), FRAME);
  assert.deepEqual([map.segs, map.zones, map.ends, map.next, map.over], [[], [], [], null, false]);
  assert.equal(map.start.x, 150);
  assert.ok(finite(map));
});

test("往目标走一步升一格，没走的是平路；没写完的不升", () => {
  const story = storyOf(routeOf([[1, { advance: true }], [1, {}], [1, { advance: true }], [1, { advance: true }, [], "partial"]], [stage(1)]), { writing: "c4" });
  assert.deepEqual(story.chapters.map((c) => c.level), [1, 1, 2, 2]);
  assert.deepEqual(story.chapters.map((c) => c.state), ["done", "done", "done", "writing"]);
  const { dots } = layoutStageRoute(story, { ...FRAME, open: "s1:1" });
  assert.equal(dots[0].y, dots[1].y);
  assert.ok(Math.abs(dots[1].y - dots[2].y - 22) < 0.01);
});

test("转折点把一张阶段卡断成两截，点哪一章就找得到它在哪一截", () => {
  const story = storyOf(routeOf([[1, {}], [1, { turning: true }], [1, {}], [2, {}]], [stage(1, { ended: true }), stage(2)]));
  const segs = segmentsOf(story);
  assert.deepEqual(segs.map((g) => [g.key, g.chapters.length, g.lastOfStage, g.pending]), [["s1:1", 2, false, false], ["s1:2", 1, true, false], ["s2:1", 1, true, true]]);
  assert.equal(segmentOf(segs, "c3"), "s1:2");
  assert.equal(segmentOf(segs, "没有"), null);
});

test("下一章：阶段没写完才有；前面还有没写完的、正在写、整张卡写完都没有；后端已经占了位的空章不另画一个", () => {
  const rows = [[1, {}]];
  assert.equal(storyOf(routeOf(rows, [stage(1)])).next.no, 2);
  assert.equal(storyOf(routeOf(rows, [stage(1, { ended: true })])).next, null);
  assert.equal(storyOf(routeOf(rows, [stage(1)]), { writing: "c1" }).next, null);
  assert.equal(storyOf(routeOf(rows, [stage(1)]), { finished: true }).next, null);
  const spare = storyOf(routeOf([[1, {}], [1, null, [], "planned"]], [stage(1)]));
  assert.deepEqual([spare.chapters.length, spare.next.no, spare.next.chapterId], [1, 2, "c2"]);
  const settled = storyOf(routeOf([[1, {}], [1, {}, [], "planned"]], [stage(1)]));
  assert.deepEqual([settled.chapters[1].state, settled.next], ["empty", null]); // 接下来是写它，不是定第 3 章
  assert.equal(storyOf(routeOf([[1, {}], [1, {}, [], "partial"]], [stage(1)])).next, null);
  assert.equal(storyOf(routeOf(rows, [stage(1)]), { draft: { kind: "turn", name: "" } }).next.turning, true);
});

test("阶段写完：终点是实的，后面出一个加号；整张卡写完就没有加号", () => {
  const route = routeOf([[1, {}]], [stage(1, { ended: true })]);
  const map = layoutStageRoute(storyOf(route), FRAME);
  assert.equal(map.ends[0].done, true);
  assert.ok(map.plus.x > map.ends[0].x);
  assert.equal(layoutStageRoute(storyOf(route, { finished: true }), FRAME).plus, null);
});

test("合着时整张图放得进框；撑开放不下时停在正在写的地方，拖不出两头", () => {
  const story = storyOf(many(84, 14));
  const shut = layoutStageRoute(story, FRAME);
  assert.equal(shut.over, false);
  assert.equal(shut.dots.length, 0); // 合着时一章一章的点不画
  const last = segmentsOf(story).at(-1).key;
  const open = layoutStageRoute(story, { ...FRAME, open: last });
  const seen = open.next.x + open.x;
  assert.ok(open.over && seen > 0 && seen < FRAME.width, `下一章在框外：${seen}`);
  const right = layoutStageRoute(story, { ...FRAME, open: ALL, pan: -99999 });
  const left = layoutStageRoute(story, { ...FRAME, open: ALL, pan: 99999 });
  assert.equal(left.x, 0);
  assert.equal(right.canRight, false);
  assert.ok(Math.abs(right.x - (FRAME.width - right.width)) < 0.01);
});

test("点着的那一章放在正中间", () => {
  const map = layoutStageRoute(storyOf(many(40, 40)), { ...FRAME, open: "s1:1", focus: "c20" });
  assert.ok(Math.abs(map.spots.c20.x + map.x - FRAME.width / 2) < 0.01);
});

test("撑开的动画：开头和合着时一样，结尾和撑开后一样", () => {
  const story = storyOf(many(30, 10));
  const at = (view) => layoutStageRoute(story, { ...FRAME, ...view }).segs.map((g) => Math.round(g.width));
  assert.deepEqual(at({ prev: null, open: "s2:1", t: 0 }), at({ open: null }));
  assert.deepEqual(at({ prev: null, open: "s2:1", t: 1 }), at({ open: "s2:1" }));
});

for (const [name, count, per] of [["一章", 1, 1], ["85 章 6 张卡", 85, 15], ["200 章 40 张卡", 200, 5]]) {
  test(`${name}：点都在上下边里，左右不倒着走，没有坏数`, () => {
    for (const width of [500, 860, 1094]) {
      const map = layoutStageRoute(storyOf(many(count, per)), { width, height: 235, open: ALL });
      assert.ok(finite(map));
      const xs = Object.values(map.spots).map((p) => p.x);
      assert.ok(xs.every((x, i) => !i || x - xs[i - 1] >= 40));
      assert.ok(Object.values(map.spots).every((p) => p.y > 60 && p.y < 235));
    }
  });
}

test("插曲挂在自己那一章正下方；放不下的收成「还有几条」", () => {
  const rows = [[1, {}, [{ event: "救出莎莎。", kinds: ["关系", "麻烦"] }]], [1, {}, Array.from({ length: 12 }, (_, i) => ({ event: "小事" + i }))]];
  const map = layoutStageRoute(storyOf(routeOf(rows, [stage(1)])), { ...FRAME, open: "s1:1" });
  assert.deepEqual([map.asides[0].text, map.asides[0].words, map.asides[0].x], ["救出莎莎", ["关系", "麻烦"], map.spots.c1.x]);
  const second = map.asides.filter((a) => a.chapter.id === "c2");
  assert.equal(second.length + map.more[0].n, 12);
  assert.ok(second.every((a) => a.y + 38 <= FRAME.height));
});

test("左右两章的插曲不压在一起", () => {
  const long = { event: "一条写得很长很长很长的插曲" };
  const map = layoutStageRoute(storyOf(routeOf(Array.from({ length: 9 }, () => [1, {}, [long]]), [stage(1)])), { ...FRAME, open: "s1:1" });
  for (let i = 1; i < map.asides.length; i++) assert.ok(map.asides[i].x - map.asides[i].half >= map.asides[i - 1].x + map.asides[i - 1].half);
});

test("他人视角写成谁的视角；没有种类的写「插曲」", () => {
  const aside = { text: "派人打听他", kinds: ["他人视角"], viewpoint: "苏清月", plants: [{ id: "x" }] };
  assert.deepEqual([asideText(aside).words, asideText(aside).plants], [["苏清月视角"], true]);
  assert.deepEqual(asideText({ ...aside, kinds: [], plants: [] }).words, ["插曲"]);
});

test("插曲埋的伏笔，后面哪几章又提到、收了，都算后续出现", () => {
  const seed = { id: "f", what: "四位神" };
  const story = storyOf(routeOf([[1, {}, [{ plants: [seed] }]], [1, { recalls: [seed] }], [1, { closes: [seed] }]], [stage(1)]));
  assert.deepEqual(story.chapters[0].asides[0].again, ["c2", "c3"]);
});

test("故事线：图上面最多三条，写得多的在前；小卡片太长就省掉中间", () => {
  const rows = Array.from({ length: 12 }, (_, i) => [1, { line_id: i < 8 ? "e" : ["a", "b", "c", "d"][i - 8] }]);
  const story = storyOf(routeOf(rows, [stage(1)]));
  const lines = ["a", "b", "c", "d", "e", "没写到"].map((id) => ({ id, name: id, color: "#000", seeds: [{ plantText: "旧债", closeStepId: null }, { plantText: "收了的", closeStepId: "p1" }] }));
  assert.deepEqual(legendOf(story, lines).map((l) => l.id), ["e", "a", "b"]);
  assert.equal(chaptersOnLine(story, "e").length, 8);
  const card = lineStory(story, lines[4]);
  assert.deepEqual([card.count, card.from, card.to, card.head.length, card.skipped, card.tail.length, card.open], [8, 1, 8, 2, 3, 3, ["旧债"]]);
  assert.equal(lineStory(story, lines[5]).count, 0);
});

test("阶段卡里提的转折点：没写到的才画，写过的不再提", () => {
  const with_ = (turns) => layoutStageRoute(storyOf(routeOf([[1, {}]], [stage(1, { turns })])), { ...FRAME, open: "s1:1" }).suggestion;
  assert.equal(with_([{ text: "写过的", chapter_id: "c1" }]), null);
  assert.equal(with_([{ text: "写过的", chapter_id: "c1" }, { text: "还没写", chapter_id: null }]).text, "还没写");
});

test("压矮：一章都没有也能画；标出正在看的那一章", () => {
  assert.equal(layoutLow(storyOf(routeOf([], [])), 700, "").roads.length, 0);
  const low = layoutLow(storyOf(many(20, 10)), 700, "c7");
  assert.equal(low.now.chapter.no, 7);
  assert.deepEqual([low.labels.length, low.roads.length], [2, 20]);
});

test("最后一章就是转折点的阶段：终点和菱形隔开，两边的字不叠", () => {
  const route = routeOf([[1, {}], [1, { turning: true }]], [stage(1, { ended: true, ending: "他撬开大门走了，手册烧掉一半" })]);
  const map = layoutStageRoute(storyOf(route), FRAME);
  const [turn, end] = [map.turns[0], map.ends[0]];
  assert.ok(end.x - turn.x > 90, `${end.x - turn.x}`);
});

test("几个终点挨得很近：结尾写窄一点，再近就只写「终点」；没到的终点挨着「还没定」就不写", () => {
  const route = routeOf(Array.from({ length: 12 }, (_, i) => [i + 1, {}]), Array.from({ length: 13 }, (_, i) => stage(i + 1, { ended: i < 12, ending: "他撬开大门走了，手册烧掉一半" })));
  const { ends } = layoutStageRoute(storyOf(route), FRAME);
  ends.slice(0, -1).filter((e) => e.fade).forEach((e) => assert.ok(e.bare || e.most, "没收窄"));
  const near = layoutStageRoute(storyOf(routeOf(Array.from({ length: 7 }, () => [1, {}]), [stage(1, { ending: "" })])), FRAME);
  assert.equal(near.ends[0].fade, 0);
});

test("这张卡一章都还没有：下一章的号接着前面几张卡数", () => {
  const route = routeOf([], [stage(1)]);
  assert.equal(storyOf(route, { firstNo: 13 }).next.no, 13);
  assert.equal(storyOf(routeOf([[1, {}]], [stage(1)]), { firstNo: 13 }).next.no, 2); // 有章就照章自己的号
});

test("最后一个终点左边挨着转折点建议、右边空着：字往右写，不压在菱形上", () => {
  const route = routeOf([], [stage(1, { ending: "营地保不住了", turns: [{ text: "撞上别的领主的兵", chapter_id: null }] })]);
  const { ends, suggestion } = layoutStageRoute(storyOf(route), FRAME);
  assert.ok(suggestion);
  assert.deepEqual([ends[0].side, ends[0].fade, ends[0].most], ["after", 1, 0]);
});

test("一章只写一条插曲：后端把它记成主要的，照样当插曲画；往目标走的、转折点、他自己写的不算", () => {
  const chapters = storyOf(routeOf([[1, { kinds: ["关系"] }], [1, { kinds: ["麻烦"], advance: true }], [1, { kinds: ["见闻"], turning: true }], [1, {}, [{}]]], [stage(1)])).chapters;
  assert.deepEqual(chapters.map((c) => c.asides.map((q) => q.id)), [["p1"], [], [], ["a4-0"]]);
  assert.deepEqual(chapters.map((c) => c.bare), [true, false, false, false]);
});

// ---- 审核 ----

test("一次撑开几截：都撑到放得下，别的还合着；撑开一截和以前一样", () => {
  const story = storyOf(routeOf([[1, {}], [1, { turning: true }], [1, {}], [2, {}], [3, {}]], [stage(1, { ended: true }), stage(2, { ended: true }), stage(3)]));
  const map = layoutStageRoute(story, { ...FRAME, open: opening(["s1:1", "s1:2"]) });
  assert.deepEqual(map.segs.map((g) => g.open), [true, true, false, false]);
  assert.deepEqual(map.dots.map((d) => d.chapter.id), ["c1", "c3"]);
  assert.equal(map.goals.length, 1); // 同一张阶段卡的两截只写一次阶段目标
});

test("正审着的那一章出了框才挪图，挪到框里就停", () => {
  assert.equal(panToSee(500, 1000), 0);
  assert.equal(panToSee(900, 1000), -180);
  assert.equal(panToSee(-50, 1000), 250);
});

const tip = (id, op, ...nos) => ({ id, op, what: "写点什么", chapterIds: nos.map((n) => "c" + n) });
const ALL_TIPS = [tip("a", "add", 3), tip("d", "drop", 4), tip("m", "merge", 5, 6), tip("t", "turn", 7), tip("a2", "add", 8), tip("d2", "drop", 9)];
const touching = (a, b) => Math.abs(a.x - b.x) < a.half + b.half && Math.abs(a.y - b.y) < 22;

test("提议：撑开的一截画图形加牌子，合着的一截一枚小圆牌；挨得再近牌子也不叠", () => {
  const aside = { kinds: ["关系"], event: "欠薇薇安一份人情" };
  const story = storyOf(routeOf(Array.from({ length: 40 }, (_, i) => [1, { advance: i % 4 === 0 }, i % 2 ? [aside] : []]), [stage(1)]));
  for (const open of [null, "s1:1"]) {
    const { tips, asides, left, right } = layoutStageRoute(story, { ...FRAME, open, focus: open ? "c6" : "", tips: ALL_TIPS });
    assert.equal(tips.shapes.length, open ? 6 : 0);
    assert.equal(tips.dots.length, open ? 0 : 6);
    const marks = tips.labels.map((l) => ({ ...l, half: open ? (textWidth(l.text, 12) + 58) / 2 : 11 }));
    assert.equal(marks.length, 6);
    marks.forEach((a, i) => marks.slice(i + 1).forEach((b) => assert.ok(!touching(a, b), `${a.text} 和 ${b.text} 叠了`)));
    for (const l of marks) {
      assert.ok(l.x - l.half >= left - 1 && l.x + l.half <= right + 1);
      for (const q of asides) assert.ok(Math.abs(q.x - l.x) >= q.half + l.half || l.y + 22 <= q.y || q.y + 38 <= l.y, `${l.text} 压着插曲`);
    }
  }
});

test("提议说的那一章没了就不画；加在最后一章后面也有地方", () => {
  const story = storyOf(routeOf([[1, {}], [1, {}]], [stage(1, { ended: true })]));
  const { tips } = layoutStageRoute(story, { ...FRAME, open: "s1:1", tips: [tip("x", "drop", 9), tip("m", "merge", 1, 9), tip("a", "add", 2)] });
  assert.deepEqual(tips.labels.map((l) => l.id), ["a"]);
  assert.ok(finite(tips));
});

test("压矮时正审着的一段底下有一道，单独一章是一个点", () => {
  const story = storyOf(many(10, 5));
  assert.equal(layoutLow(story, 800, "").lit, null);
  assert.equal(layoutLow(story, 800, "", ["c2", "c3"]).lit.only, null);
  assert.equal(layoutLow(story, 800, "", ["c2"]).lit.only.chapter.id, "c2");
});
