// frontend/js/route/layout.js：剧情路线图的排布。node --test 直接跑。
import assert from "node:assert/strict";
import { test } from "node:test";
import { GEO, cutRange, cutX, isContiguous, layoutRoute, levelStep, nearestCut, nextLevel, panOffset, pickSteps, placeLineCard, roadState, roadY, stageSilhouette, stepNumber } from "../../frontend/js/route/layout.js";

const step = (i, stage, over = {}) => ({ id: "r" + i, stageId: stage, event: "变故" + i, choice: "选择" + i, result: { ok: true, text: "结果" + i, tone: null }, altCount: 0, ...over });
const run = (n, perStage = 5, over = () => ({})) => Array.from({ length: n }, (_, i) => step(i + 1, "s" + Math.floor(i / perStage), over(i)));

test("没有步：不报错，只有起点", () => {
  const layout = layoutRoute([]);
  assert.deepEqual([layout.nodes, layout.tail, layout.dividers, layout.zones], [[], null, [], []]);
  assert.deepEqual(layout.origin, { x: GEO.x0, y: 150 });
  assert.equal(layout.width, GEO.x0 + 140);
});

test("只有一步：一个圆点、一段尾巴、一个分区", () => {
  const layout = layoutRoute([step(1, "a")]);
  assert.equal(layout.nodes.length, 1);
  assert.equal(layout.nodes[0].x, GEO.x0 + 150);
  assert.ok(layout.tail.to > layout.tail.from);
  assert.deepEqual(layout.zones.map((z) => [z.id, z.x, z.empty]), [["a", GEO.firstZoneX, false]]);
});

test("高低：达成往上、未达成往下；新情况同向 1.5 格，反向半格", () => {
  assert.equal(levelStep({ ok: true, tone: null }), 1);
  assert.equal(levelStep({ ok: false, tone: null }), -1);
  assert.equal(levelStep({ ok: true, tone: "good" }), 1.5);
  assert.equal(levelStep({ ok: true, tone: "bad" }), 0.5);
  assert.equal(levelStep({ ok: false, tone: "bad" }), -1.5);
  assert.equal(levelStep({ ok: false, tone: "good" }), -0.5);
  assert.equal(levelStep(null), 0);
  // 离顶越近走得越少，永远到不了上限
  let level = 0;
  for (let i = 0; i < 50; i++) level = nextLevel(level, { ok: true, tone: "good" });
  assert.ok(level < GEO.levelCap && level > 3.9);
});

for (const [name, ok] of [["全达成", true], ["全未达成", false]]) {
  test(`300 步${name}：圆点和字都不出图的上下边`, () => {
    const layout = layoutRoute(run(300, 20, () => ({ result: { ok, text: "结果", tone: ok ? "good" : "bad" } })));
    for (const n of layout.nodes) {
      assert.ok(n.y >= GEO.top + 40 && n.y <= GEO.bottom, `第 ${n.index + 1} 步的 y=${n.y}`);
      if (n.captionBox) assert.ok(n.captionBox.y + n.captionBox.height <= GEO.height, `第 ${n.index + 1} 步路下的字出了下边`);
    }
    assert.equal(layout.dividers.length, 14); // 15 张阶段卡，分界线少一条
  });
}

test("圆点从左到右一个比一个靠后，路首尾相接", () => {
  const layout = layoutRoute(run(36, 6, (i) => ({ result: { ok: i % 3 !== 0, text: "结果", tone: i % 2 ? "bad" : null } })));
  layout.nodes.forEach((n, i) => {
    if (!i) return;
    assert.ok(n.x > layout.nodes[i - 1].x);
    assert.equal(n.roadFrom, layout.nodes[i - 1].x);
    assert.equal(n.yFrom, layout.nodes[i - 1].y);
  });
  assert.ok(layout.width > layout.nodes.at(-1).x);
});

test("没有变故的步：不报错，占位窄、没有上方的字，前后的步照常排", () => {
  const steps = run(6, 3);
  steps[2] = { ...steps[2], event: "" };
  steps[4] = { ...steps[4], event: "", choice: "", result: null };
  const layout = layoutRoute(steps);
  assert.deepEqual(layout.nodes.map((n) => n.hasEvent), [true, true, false, true, false, true]);
  assert.equal(layout.nodes[2].labelWidth, 24);
  assert.deepEqual([layout.nodes[2].line1, layout.nodes[2].line2], ["", ""]);
  assert.equal(layout.nodes[5].captionBox, undefined); // 上一步没有选择也没有结果：路下面不写字
  assert.equal(stageSilhouette(layout, "s0").dots.length, 2); // 小起伏上不画没有变故的步
});

test("等作者选的一步：后面不画尾巴，留出小面板的位置", () => {
  const steps = run(3, 3);
  steps[2] = { ...steps[2], pending: true, choice: "", result: null, altCount: 3 };
  const layout = layoutRoute(steps);
  assert.equal(layout.tail, null);
  assert.deepEqual(layout.nodes[2].stubs, []);
  assert.ok(layout.nodes[2].ask.x > layout.nodes[2].x);
  assert.ok(layout.width >= layout.nodes[2].ask.x + GEO.askWidth);
});

test("没选的选项：有几条画几根灰短线，最多 3 根", () => {
  const layout = layoutRoute([step(1, "a", { altCount: 1 }), step(2, "a", { altCount: 7 }), step(3, "a")]);
  assert.deepEqual(layout.nodes.map((n) => n.stubs.length), [1, 3, 0]);
});

test("还没推演的卡不漏：夹在中间的、排在最后的、排在最前的都占一格", () => {
  const steps = [step(1, "c2"), step(2, "c2"), step(3, "c4")];
  const layout = layoutRoute(steps, { zones: ["c1", "c2", "c3", "c4", "c5", "c6"] });
  assert.deepEqual(layout.zones.map((z) => [z.id, z.empty]), [["c1", true], ["c2", false], ["c3", true], ["c4", false], ["c5", true], ["c6", true]]);
  // 分区一个接一个，不重叠也不留缝，最后一个到图的右边
  layout.zones.forEach((z, k) => assert.equal(z.x + z.width, k + 1 < layout.zones.length ? layout.zones[k + 1].x : layout.width));
  assert.ok(layout.zones.every((z) => !z.empty || z.width >= GEO.emptyZone));
  // 每一步都落在自己那张卡的分区里
  for (const n of layout.nodes) {
    const zone = layout.zones.find((z) => z.id === n.stageId);
    assert.ok(n.x > zone.x && n.x < zone.x + zone.width);
  }
  // 中间隔着没推演的卡的分界线不能拖
  assert.deepEqual(layout.dividers.map((d) => d.movable), [false]);
});

test("一张卡都没推演：只有虚的分区", () => {
  const layout = layoutRoute([], { zones: ["a", "b"] });
  assert.deepEqual(layout.zones.map((z) => [z.id, z.empty, z.x]), [["a", true, GEO.firstZoneX], ["b", true, GEO.firstZoneX + GEO.emptyZone]]);
  assert.equal(layout.width, GEO.firstZoneX + 2 * GEO.emptyZone);
});

test("不传 zones：只按步自己的 stageId 分区", () => {
  const layout = layoutRoute(run(6, 3));
  assert.deepEqual(layout.zones.map((z) => z.id), ["s0", "s1"]);
  assert.equal(layout.dividers[0].x, layout.zones[1].x);
  assert.equal(layout.dividers[0].movable, true);
});

test("拖分界线：吸附到最近的两步之间，两边的卡各至少留一步", () => {
  const layout = layoutRoute(run(9, 3)); // 三张卡：0-2、3-5、6-8
  const [first, second] = layout.dividers;
  assert.deepEqual(cutRange(layout, first), [1, 5]);
  assert.deepEqual(cutRange(layout, second), [4, 8]);
  const cutX = (i) => layout.nodes[i].x - layout.nodes[i].labelWidth / 2 - 12;
  assert.equal(nearestCut(layout, 1, 5, cutX(4) + 3), 4);
  assert.equal(nearestCut(layout, 1, 5, -500), 1); // 拖出左边也不越过第一步
  assert.equal(nearestCut(layout, 1, 5, 1e6), 5);
});

test("选几步：Ctrl 加减一步，Shift 从上次那步连到这一步，结果按图上的先后", () => {
  const layout = layoutRoute(run(8, 4));
  assert.deepEqual(pickSteps(layout, [], "", "r5", false), ["r5"]);
  assert.deepEqual(pickSteps(layout, ["r5"], "r5", "r2", false), ["r2", "r5"]);
  assert.deepEqual(pickSteps(layout, ["r5"], "r5", "r2", true), ["r2", "r3", "r4", "r5"]);
  assert.deepEqual(pickSteps(layout, ["r2", "r5"], "r5", "r5", false), ["r2"]);
  assert.equal(isContiguous(layout, ["r2", "r3", "r4"]), true);
  assert.equal(isContiguous(layout, ["r2", "r4"]), false);
  assert.equal(isContiguous(layout, []), false);
});

test("左右移动：目标放到窗口正中，两头不越界；图比窗口窄就不动", () => {
  assert.equal(panOffset(1000, 3000, 800), -600);
  assert.equal(panOffset(0, 3000, 800), 0);
  assert.equal(panOffset(99999, 3000, 800), -2200);
  assert.equal(panOffset(300, 500, 800), 0);
});

test("一段路画成什么样：没确认的黄、没写的空心、还没分章的和写了的都是实心", () => {
  assert.equal(roadState({ unconfirmed: true, written: false }), "ai");
  assert.equal(roadState({ written: false }), "hollow");
  assert.equal(roadState({ written: true }), "done");
  assert.equal(roadState({ written: null }), "done");
  assert.equal(roadState({}), "done");
});

test("步号：外面给了就用外面的（卷纲页写卡内第几步），没给按先后数", () => {
  const steps = [{ id: "a" }, { id: "b", no: 7 }, { id: "c", no: "2" }];
  assert.deepEqual([0, 1, 2].map((i) => stepNumber(steps, i)), [1, 7, "2"]);
});

test("分界线的位置就是分区的左边界", () => {
  const layout = layoutRoute(run(6, 3));
  assert.equal(cutX(layout.nodes[3]), layout.zones[1].x);
  assert.equal(cutX(layout.nodes[3]), layout.dividers[0].x);
});

test("路是两头平的曲线：端点的高度就是两个圆点的高度", () => {
  assert.equal(roadY(0, 10, 100, 50, 0), 10);
  assert.equal(roadY(0, 10, 100, 50, 100), 50);
  assert.equal(roadY(0, 10, 100, 50, 50), 30);
  assert.equal(roadY(0, 10, 100, 50, -20), 10);
});

test("线卡的位置：整张在窗口里，挑压住文字最少的一处", () => {
  const view = { x: 0, y: 0, width: 800, height: 400 };
  const card = { width: 292, height: 160 };
  const free = placeLineCard({ x: 300, y: 150 }, card, view, []);
  assert.deepEqual([free.x, free.y], [316, 168]); // 没有字要躲：鼠标右下
  const label = { x: 300, y: 160, width: 320, height: 190 }; // 右下有一大块字
  const moved = placeLineCard({ x: 300, y: 150 }, card, view, [label]);
  assert.ok(moved.covered < free.covered + 1 && (moved.x !== free.x || moved.y !== free.y));
  for (const mouse of [{ x: 790, y: 395 }, { x: 2, y: 2 }]) {
    const at = placeLineCard(mouse, card, view, [label]);
    assert.ok(at.x >= 0 && at.x + card.width <= view.width && at.y >= 0 && at.y + card.height <= view.height);
  }
});

test("200 步排一次很快（拖动、展开不靠重排）", () => {
  const steps = run(200, 17, (i) => ({ result: { ok: i % 2 === 0, text: "结果", tone: i % 3 ? null : "good" }, altCount: i % 4 }));
  const t0 = performance.now();
  for (let i = 0; i < 20; i++) layoutRoute(steps);
  assert.ok((performance.now() - t0) / 20 < 20, "排一次超过 20 毫秒");
});

// 这组数是拿调查时抄下的画布算法（报告文件夹 画布源/FinalCard_路线图布局.mjs）跑出来的。改了算法这里会变，要重新和画布核对
test("和画布算法跑出来的数字一样", () => {
  const steps = run(15, 4, (i) => ({ result: { ok: i % 3 !== 1, text: "结果" + i, tone: i % 4 === 0 ? "good" : i % 5 === 0 ? "bad" : null }, altCount: i % 3 }));
  const layout = layoutRoute(steps);
  assert.equal(layout.width, 3048);
  assert.deepEqual(layout.nodes.slice(0, 4).map((n) => [n.x, n.y]), [[364, 227.7], [540, 136.3], [716, 220.1], [892, 161.1]]);
  assert.deepEqual(layout.dividers.map((d) => d.x), [1018, 1726, 2442]);
  assert.equal(layout.nodes[1].path, "M364 227.7C422.6666666666667 227.7 481.3333333333333 136.3 540 136.3");
  assert.deepEqual(layout.tail.captionBox, { x: 2903, y: 183, width: 72, height: 44 });
});

test("结果写得再长，也不把两步撑开", () => {
  const steps = (text) => ["a", "b"].map((id) => ({ id, stageId: "s", event: "", choice: "走", result: { ok: true, text, tone: null } }));
  const [short, long] = ["过了河，又走了好远的一段路", "过了河，又走了好远的一段路。" + "后面还有很多话。".repeat(60)].map((text) => layoutRoute(steps(text)));
  assert.equal(long.width, short.width);
  assert.equal(long.nodes[1].roadCaption.result.text, "过了河，又走了好远的一段路");
  assert.ok(layoutRoute(steps("字".repeat(99))).nodes[1].roadCaption.result.text.endsWith("…"));
});
