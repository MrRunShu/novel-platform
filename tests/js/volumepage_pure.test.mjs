// 卷纲页里不碰页面的纯函数：进度、下一步、整卷接成一条路、一排格子。
import assert from "node:assert/strict";
import { test } from "node:test";
import { countCards, describeCards, joinRoute, layoutVolume, nextStep, stripCells } from "../../frontend/js/volumepage/volumeModel.js";
import { VOLUMES } from "../ui_gallery_worldvolume/volumeData.js";

const cardsOf = (name) => describeCards(VOLUMES[name]());

test("进度和三种状态", () => {
  assert.deepEqual(countCards(cardsOf("volume")), { cards: 4, done: 1, blank: 2, pushed: 2, lastChapter: 41, state: "writing" });
  assert.equal(countCards(cardsOf("volume-empty")).state, "new");
  assert.equal(countCards(cardsOf("volume-done")).state, "done");
});

test("下一步的四种情况", () => {
  const next = (name) => [nextStep(cardsOf(name)).kind, nextStep(cardsOf(name)).card?.no];
  assert.deepEqual(next("volume-empty"), ["empty", undefined]);
  assert.deepEqual(next("volume"), ["write", "②"]);
  assert.deepEqual(next("volume-blank"), ["push", "①"]);
  assert.deepEqual(next("volume-done"), ["done", undefined]);
});

test("整卷的路：步号写卡内第几步；没推演的卡夹在中间也占一格；没有变故的步不报错", () => {
  const route = joinRoute(cardsOf("volume-gap"));
  assert.deepEqual(route.steps.map((s) => s.no), [1, 2, 3, 4, 1, 2, 3]);
  const { zones, nodes } = layoutVolume(route);
  assert.deepEqual(zones.map((z) => [z.id, z.empty]), [["c1", false], ["c2", true], ["c3", false]]);
  assert.ok(nodes.some((n) => !n.hasEvent));
  assert.deepEqual(route.now, { beforeStepId: "c3-1", chapter: 38 });
  assert.equal(joinRoute(cardsOf("volume-done")).now, null);
});

test("一排格子：转折取前一张最后那个变故；前一张没推演就没有转折，细路上也不带线", () => {
  const groups = cardsOf("volume-gap").map((c) => ({ ...c, steps: c.steps.map((s) => ({ ...s, cardStageId: s.stageId })) }));
  const cells = stripCells(groups);
  assert.equal(cells[0].turn, null);
  assert.equal(cells[1].turn.event, "旧箱子，裂开了"); // 第 4 步没有变故，往前找
  assert.deepEqual([cells[2].turn.step, cells[2].turn.segment], [null, null]);
  assert.deepEqual(cells[0].dividers, [50]);
  assert.equal(cells[1].shape.length, 0);
});

test("细路：同一条线连着几步算一段，名字最多占到下一个名字前；再出现时标出来", () => {
  const step = (id, lineId) => ({ id, lineId, event: "", written: true });
  const [cell] = stripCells([{ id: "x", steps: [step("1", "a"), step("2", "a"), step("3", null), step("4", "a")] }]);
  assert.deepEqual(cell.segments.map((s) => [s.starts, s.ends, s.again, s.room]), [[true, false, false, 3], [false, true, false, 2], [false, false, false, 1], [true, true, true, 1]]);
});

