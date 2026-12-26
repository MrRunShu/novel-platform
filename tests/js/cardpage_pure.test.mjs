// 故事卡页不碰页面的纯函数：阶段卡和章怎么拼、按章排、细路、调整范围、底条「下一步」每一行。
// 单独跑：node --test tests/js/cardpage_pure.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { NEXT } from "../../frontend/js/cardpage/labels.js";
import { chapterBlocks, foldChapters, inboxRows, paragraphs, rangeChange, rangeLimits, redoPlan, stageViews, tileGrow, todoCount } from "../../frontend/js/cardpage/model.js";
import { nextStep } from "../../frontend/js/cardpage/nextStep.js";
import { circled, jobText } from "../../frontend/js/labels/base.js";
import { lineRuns } from "../../frontend/js/route/layout.js";

const stages = [{ id: "a", name: "一" }, { id: "b", name: "二" }, { id: "c", name: "三" }];
const steps = [
  { id: "s1", stageId: "a", lineId: "x", written: true },
  { id: "s2", stageId: "a", lineId: "x", written: true },
  { id: "s3", stageId: "b", lineId: "", written: true },
  { id: "s4", stageId: "b", lineId: "y", written: false },
  { id: "s5", stageId: "c", lineId: "x", written: false },
  { id: "s6", stageId: "c", lineId: "x", written: false },
];
const chapter = (no, status, stepIds, more = {}) => ({ id: "c" + no, no, title: "章" + no, status, stepIds, ...more });
const chapters = [chapter(1, "done", ["s1"]), chapter(2, "done", ["s2", "s3"]), chapter(3, "none", ["s4"]), chapter(4, "none", ["s4"]), chapter(5, "none", ["s5", "s6"])];
const card = { phase: "writing" };

test("编号：圆圈数字到 ⑳，之后写数字", () => {
  assert.deepEqual([1, 9, 10, 20, 21].map(circled), ["①", "⑨", "⑩", "⑳", "21"]);
});

test("阶段卡、步、章拼到一起：章放在它第一步所在的那张；当前 = 下一章要写的那张", () => {
  const views = stageViews(stages, steps, chapters);
  assert.deepEqual(views.map((v) => [v.label, v.stepSpan, v.chapterSpan, v.writtenSteps, v.current]), [
    ["①", { from: 1, to: 2 }, { from: 1, to: 2 }, 2, false],
    ["②", { from: 3, to: 4 }, { from: 3, to: 4 }, 1, true],
    ["③", { from: 5, to: 6 }, { from: 5, to: 5 }, 0, false],
  ]);
});

test("没有步的阶段卡、没有章的卡都不报错", () => {
  const views = stageViews([{ id: "z" }], [], []);
  assert.deepEqual([views[0].steps, views[0].stepSpan, views[0].chapterSpan, views[0].current], [[], null, null, false]);
});

test("按章排：一章几步排在这一章下面；一步跨几章，几个章头连着排、共用这一步；没分章的自成一块", () => {
  const views = stageViews(stages, steps, chapters);
  const shape = (items, list) => chapterBlocks(items, list).map((b) => [b.heads.map((c) => c.no), b.steps.map((s) => s.no)]);
  assert.deepEqual(shape(views[0].steps, chapters), [[[1], [1]], [[2], [2]]]);
  assert.deepEqual(shape(views[1].steps, chapters), [[[2], [3]], [[3, 4], [4]]]); // 第 2 章跨两张阶段卡：两张里都有它的章头
  assert.deepEqual(shape(views[2].steps, chapters), [[[5], [5, 6]]]);
  assert.deepEqual(shape(views[2].steps, []), [[[], [5, 6]]]);
});

test("章列表：写完不到 3 章不折；3 章以上折前面的，留最后一章写完的", () => {
  assert.equal(foldChapters(chapters).folded.length, 0);
  const many = [1, 2, 3, 4].map((n) => chapter(n, "done", [])).concat(chapter(5, "none", []));
  const parts = foldChapters(many);
  assert.deepEqual([parts.folded.map((c) => c.no), parts.rows.map((c) => c.no)], [[1, 2, 3], [4, 5]]);
  const all = foldChapters([1, 2, 3].map((n) => chapter(n, "done", [])));
  assert.deepEqual([all.folded.map((c) => c.no), all.rows.map((c) => c.no)], [[1, 2], [3]]);
});

test("细路：线开始那一截写线名，同一条线后来又出现算「又出现」；线名最多占到下一个线名为止", () => {
  const views = stageViews(stages, steps, chapters);
  const seen = new Set();
  const segs = views.map((v) => lineRuns(v.steps.map((s) => s.step), seen));
  assert.deepEqual(segs[0].map((s) => [s.starts, s.again, s.ends, s.room]), [[true, false, false, 2], [false, false, true, 1]]);
  assert.deepEqual(segs[1].map((s) => [s.lineId, s.starts, s.room]), [["", false, 1], ["y", true, 1]]);
  assert.deepEqual(segs[2].map((s) => [s.starts, s.again]), [[true, true], [false, false]]);
});

test("一张阶段卡占多宽：步多的略宽，夹在 1 到 1.4", () => {
  assert.deepEqual([0, 2, 30].map(tileGrow), [1, 1, 1.4]);
  assert.ok(tileGrow(4) > 1.19 && tileGrow(4) < 1.21);
});

test("调整范围：第一张的开头、最后一张的结尾不能动；不能把相邻的一张整张吞掉", () => {
  const views = stageViews(stages, steps, chapters);
  assert.deepEqual(rangeLimits(views, 0), { minFirst: 1, maxLast: 3, fixedStart: true, fixedEnd: false });
  assert.deepEqual(rangeLimits(views, 1), { minFirst: 2, maxLast: 5, fixedStart: false, fixedEnd: false });
  assert.deepEqual(rangeLimits(views, 2), { minFirst: 4, maxLast: 6, fixedStart: false, fixedEnd: true });
});

test("调整范围：算出纳入、移出哪几步", () => {
  assert.deepEqual(rangeChange({ from: 8, to: 11 }, 6, 11), { takenIn: [{ from: 6, to: 7 }], movedOut: [] });
  assert.deepEqual(rangeChange({ from: 8, to: 11 }, 9, 12), { takenIn: [{ from: 12, to: 12 }], movedOut: [{ from: 8, to: 8 }] });
  assert.deepEqual(rangeChange({ from: 8, to: 11 }, 8, 11), { takenIn: [], movedOut: [] });
});

test("待处理：批量的一条展开成一样一行；优化建议排最后、不算进件数", () => {
  const items = [
    { id: "t", kind: "tip", type: "proposal", title: "建议", body: "可选" },
    { id: "n", kind: "new", type: "batch", groups: [{ kind: "setting", items: [{ id: "a", name: "甲", text: "第 1 步" }, { id: "b", name: "乙" }] }] },
    { id: "e", kind: "error", type: "error", title: "出错" },
  ];
  assert.deepEqual(inboxRows(items).map((r) => [r.rowId, r.title, r.sub, r.pick]), [["n:a", "甲", "设定 · 第 1 步", "a"], ["n:b", "乙", "设定", "b"], ["e", "出错", undefined, undefined], ["t", "建议", "可选", undefined]]);
  assert.equal(todoCount(items), 3);
});

test("待处理的按钮：和聊天里那张卡同一套回答；要细看、要填的只负责去聊天里展开", () => {
  const keys = (item) => inboxRows([{ id: "x", kind: "decision", title: "", ...item }])[0].buttons.map((b) => b.key);
  assert.deepEqual(keys({ type: "error" }), ["yes"]);
  assert.deepEqual(keys({ type: "error", no: "手动处理" }), ["yes", "no"]);
  assert.deepEqual(keys({ type: "proposal", more: [{ key: "line", text: "留作故事线" }] }), ["yes", "line", "no"]);
  for (const type of ["question", "confirm", "push"]) assert.deepEqual(keys({ type }), ["open"]);
});

test("调整走向：能接回紧挨着的下一步；算出重推几步、其中几步已写成章", () => {
  assert.deepEqual(redoPlan(steps, "s1", ""), { candidates: ["s2", "s3", "s4", "s5", "s6"], redoCount: 5, writtenCount: 2 });
  assert.deepEqual(redoPlan(steps, "s1", "s3"), { candidates: ["s2", "s3", "s4", "s5", "s6"], redoCount: 1, writtenCount: 1 });
  assert.deepEqual(redoPlan(steps, "s5", "s6"), { candidates: ["s6"], redoCount: 0, writtenCount: 0 });
});

test("正文拆成段：空一行才算一段，和后端一样", () => {
  assert.deepEqual(paragraphs("一\n还是一\n\n\n二\r\n\r\n三"), ["一\n还是一", "二", "三"]);
  assert.deepEqual(paragraphs(""), []);
});

// 底条「下一步」：F1 第 5 节的每一行
const ask = (over) => nextStep({ card, stages, steps, chapters, run: null, todoCount: 0, viewing: null, ...over });
const keys = (plan) => plan.actions.map((a) => a.key);

test("下一步：空白卡", () => {
  const plan = ask({ stages: [], steps: [], chapters: [] });
  assert.deepEqual([plan.text, plan.hint, keys(plan), plan.busy], [NEXT.empty, NEXT.emptyHint, ["add-step", "push"], false]);
});

test("下一步：只存了梗概", () => {
  const plan = ask({ stages: [{ id: "a", premise: "一句话" }], steps: [], chapters: [] });
  assert.deepEqual([plan.text, keys(plan)], [NEXT.hasPremise(1), ["push"]]);
});

test("下一步：正在推演、等作者选时没有按钮；等选时不写「正在推演」", () => {
  const pushing = ask({ run: { kind: "push", state: "running" } });
  assert.deepEqual([pushing.text, pushing.busy, keys(pushing)], [NEXT.pushing, true, ["stop"]]);
  assert.deepEqual([pushing.hint, ask({ run: { kind: "push", state: "running", asks: true } }).hint], ["", NEXT.pushingHint]); // 选了完全不问，不说会暂停
  const waiting = ask({ run: { kind: "push", state: "waiting" } });
  assert.deepEqual([waiting.text, waiting.busy, keys(waiting)], [NEXT.waiting, false, ["stop"]]);
});

test("下一步：推完、有没处理的 → 说有几件，也能直接规划章节", () => {
  const plan = ask({ card: { phase: "review" }, chapters: [], todoCount: 9 });
  assert.deepEqual([plan.text, keys(plan), plan.actions[1].label], [NEXT.todo(9), ["push", "plan"], "规划章节"]);
});

test("下一步：没分章 → 规划章", () => {
  const plan = ask({ chapters: [] });
  assert.deepEqual([plan.text, keys(plan)], [NEXT.needPlan(6), ["push", "plan"]]);
});

test("下一步：该写下一章 → 点一次就写；带「查看上一章」，来源是全部几步", () => {
  const plan = ask({});
  assert.deepEqual([plan.text, plan.hint, keys(plan)], [NEXT.nextChapter(3, "章3"), NEXT.source({ from: 4, to: 4 }), ["open-prev", "write"]]);
  assert.deepEqual(plan.actions.map((a) => a.chapterId), ["c2", "c3"]);
  const wide = ask({ chapters: chapters.map((c) => (c.no === 3 ? { ...c, stepIds: ["s5", "s4"] } : c)) });
  assert.equal(wide.hint, "来源：第 4–5 步");
});

test("下一步：看着没写的章 → 写这一章；看着没写完的 → 继续生成，另给重写", () => {
  const none = ask({ viewing: chapters[2] });
  assert.deepEqual([none.text, keys(none), none.actions[0].chapterId], [NEXT.chapterNone(3), ["write"], "c3"]);
  const half = ask({ viewing: { ...chapters[2], status: "half" } });
  assert.deepEqual([half.text, keys(half)], [NEXT.chapterHalf(3), ["rewrite", "resume"]]);
});

test("下一步：下一章写到一半 → 底条直接「继续生成」", () => {
  const plan = ask({ chapters: chapters.map((c) => (c.no === 3 ? { ...c, status: "half" } : c)) });
  assert.deepEqual([plan.text, keys(plan), plan.actions[1].chapterId], [NEXT.chapterHalf(3), ["open-prev", "resume"], "c3"]);
});

test("下一步：看着写完的章 → 还是指向下一章；正在看上一章时不再给「查看上一章」", () => {
  assert.deepEqual(keys(ask({ viewing: chapters[0] })), ["open-prev", "write"]);
  assert.deepEqual(keys(ask({ viewing: chapters[1] })), ["write"]);
});

test("下一步：正在写", () => {
  const plan = ask({ run: { kind: "write", state: "running", n: 15, phase: "checking" }, viewing: chapters[2] });
  assert.deepEqual([plan.text, plan.busy, keys(plan)], ["第 15 章 · 正在检查", true, ["stop"]]);
});

test("下一步：全写完了", () => {
  const plan = ask({ chapters: chapters.map((c) => ({ ...c, status: "done" })) });
  assert.deepEqual([plan.text, plan.actions], [NEXT.allDone, []]);
});

test("正在干的活：每一种都有话说，不认识的种类也不出错", () => {
  assert.equal(jobText({ kind: "expand" }), "正在展开阶段卡");
  assert.equal(jobText({ kind: "plan" }), "正在规划章节");
  assert.equal(jobText({ kind: "以后新加的", phase: "writing" }), "AI 正在处理 · 正在写正文");
});
