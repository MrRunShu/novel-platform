// 书架、总览、线库、正文里不碰页面的部分。
import assert from "node:assert/strict";
import test from "node:test";
import { MAP, centerOffset, clampOffset, gapTier, layoutLine, layoutMini, layoutOverview, lineStat, writtenIn, zonePad } from "../../frontend/js/linespage/layout.js";
import { NO_LINE, chapterNumber, lineSections, lineViews, relationList, relationsAt, seedGroups, seedState } from "../../frontend/js/linespage/model.js";
import { lineStatus } from "../../frontend/js/linespage/labels.js";
import { bigText, rowMeta } from "../../frontend/js/overviewpage/labels.js";
import { storyCounts, storyRows, usageShares } from "../../frontend/js/overviewpage/model.js";
import { pageTitle, progressText } from "../../frontend/js/readpage/labels.js";
import { cardProgress, flattenToc, missingRanges, pageIndex, paragraphs } from "../../frontend/js/readpage/pages.js";
import { latestBook, shownBooks } from "../../frontend/js/shelfpage/books.js";
import { bookName, whereText } from "../../frontend/js/shelfpage/labels.js";
import { whenText } from "../../frontend/js/ui/when.js";

const progress = { last: 42, ranges: [[1, 14], [21, 32], [35, 42]] };
const step = (id, order, chapters, ok = true, more = {}) => ({ id, order, card_id: "c1", chapters, event: "变故", choice: "选择", result: ok === null ? null : { ok, text: "结果", tone: null, extra: "" }, relations: [], ...more });
const line = (id, steps, more = {}) => ({ id, name: id, intro: "", color: "#A9713F", closed: false, people: [], steps, ...more });
const run = (n, make = (i) => step("s" + i, i, [i + 1, i + 1])) => Array.from({ length: n }, (_, i) => make(i));

// ---- 线的排布 ----

test("没有步、一步都能排", () => {
  const none = lineStat([], { progress });
  assert.equal(none.tier, "none");
  assert.deepEqual(layoutLine(none).nodes, []);
  assert.equal(layoutMini(none), null);
  const one = layoutLine(lineStat([step("a", 1, [42, 42])], { progress }));
  assert.equal(one.nodes[0].x, MAP.firstX);
  assert.equal(one.end.x, MAP.firstX + MAP.tail);
});

test("先后按 order，不按章号", () => {
  const stat = lineStat([step("b", 2, [1, 1]), step("a", 1, [9, 9])], { progress });
  assert.deepEqual(stat.steps.map((s) => s.id), ["a", "b"]);
});

test("没分章的步：空心、虚线、和前后都不算间隔", () => {
  const stat = lineStat([step("a", 1, [1, 1]), step("b", 2, null), step("c", 3, [40, 40])], { progress });
  const map = layoutLine(stat);
  assert.deepEqual(stat.parts[1], { state: "none", last: 0, unplanned: true });
  assert.deepEqual(map.roads.map((r) => r.planned), [false, true, false]);
  assert.deepEqual(map.dots, []);
  assert.equal(map.nodes[2].x, MAP.firstX + 2 * MAP.stepGap);
});

test("间隔三档的边界", () => {
  assert.deepEqual([0, 2, 3, 15, 16].map(gapTier), [0, 0, 1, 1, 2]);
  const map = layoutLine(lineStat([step("a", 1, [1, 1]), step("b", 2, [5, 5]), step("c", 3, [22, 22]), step("d", 4, [25, 25])], { progress }));
  assert.deepEqual(map.dots.filter((d) => d.chapters).map((d) => d.chapters), [3, 16]);
});

test("几百步也不出上下界，高低有起伏", () => {
  for (const pick of [() => true, () => false, (i) => i % 3 > 0]) {
    const map = layoutLine(lineStat(run(300, (i) => step("s" + i, i, [i + 1, i + 1], pick(i))), { progress: { last: 300, ranges: [[1, 300]] } }));
    for (const n of map.nodes) assert.ok(n.y >= MAP.top - 0.1 && n.y <= MAP.bottom + 0.1);
    assert.notEqual(map.nodes[0].y, map.nodes[1].y);
  }
});

test("写了几章按区间算；多久没出现只数写完的章", () => {
  assert.deepEqual(writtenIn(progress.ranges, 13, 22), { done: 4, last: 22 });
  const stat = lineStat([step("a", 1, [14, 14]), step("b", 2, [17, 19])], { progress });
  assert.equal(stat.seen, 14); // 17～19 排了没写，不算出现过
  assert.equal(stat.idle, 20); // 21～32、35～42
  assert.equal(lineStat([step("a", 1, [13, 16])], { progress }).parts[0].state, "part");
  const tierAt = (last) => lineStat([step("a", 1, [1, 1])], { progress: { last, ranges: [[1, last]] } }).tier;
  assert.deepEqual([4, 5, 25, 26].map(tierAt), ["hot", "mid", "mid", "cold"]);
  assert.equal(lineStat([step("a", 1, [50, 51])], { progress }).tier, "new");
});

test("一条线的状态写什么", () => {
  const at = (steps, closed) => lineStatus(lineStat(steps, { closed, progress })).main;
  assert.equal(at([]), "暂无步骤");
  assert.equal(at([step("a", 1, [42, 42])]), "最新一章");
  assert.equal(at([step("a", 1, [40, 40])]), "2 章前");
  assert.equal(at([step("a", 1, [30, 30])]), "10 章未出现");
  assert.equal(at([step("a", 1, [50, 50])]), "已规划，未写");
  assert.equal(at([step("a", 1, [3, 4])], true), "完结于第 4 章");
  assert.equal(at([step("a", 1, null)], true), "已完结");
});

test("横移夹在两头之间；分区的名字留在看得见的地方", () => {
  const map = layoutLine(lineStat(run(10), { progress }));
  assert.equal(clampOffset(map, 800, Infinity), map.width - 800);
  assert.equal(clampOffset(map, 5000, 100), 0);
  assert.equal(centerOffset(map, 800, 0), 0);
  assert.equal(zonePad(map.zones[0], map, 300), 300);
  const marks = layoutOverview(map).marks;
  assert.ok(Math.abs(marks.reduce((n, m) => n + m.hitWidth, 0) - 100) < 1e-6);
});

test("小起伏超过 14 步只画最后一个点", () => {
  const mini = (n) => layoutMini(lineStat(run(n), { progress }));
  assert.equal(mini(14).dots.length, 14);
  assert.deepEqual(mini(15).dots.map((d) => d.last), [true]);
});

// ---- 线和线的关系 ----

test("交汇的步也画到对方图上，并入、引出不画", () => {
  const lines = [
    line("army", [step("a", 17, [17, 19], true, { relations: [{ kind: "hit", line_id: "sword" }, { kind: "spawn", line_id: "debt" }] })]),
    line("sword", [step("b", 14, [14, 14])]),
    line("debt", []),
  ];
  const views = lineViews(lines, progress);
  assert.deepEqual(views.map((v) => v.stat.steps.map((s) => s.id)), [["a"], ["b", "a"], []]);
  assert.deepEqual(relationsAt(views[1].stat.steps[1], "sword"), [{ kind: "hit", line_id: "army", incoming: true, own: false }]);
  assert.deepEqual(relationList(lines[2], lines).map((r) => [r.kind, r.incoming, r.line.id]), [["spawn", true, "army"]]);
  assert.deepEqual(relationList(lines[0], lines).map((r) => [r.kind, r.incoming, r.line.id]), [["hit", false, "sword"], ["spawn", false, "debt"]]);
});

test("列表：没有步的最前，搜索时进行中和已完结一起搜", () => {
  const views = lineViews([line("旧", [step("a", 1, [3, 3])]), line("新", [step("b", 2, [40, 40])]), line("空", []), line("完", [step("c", 3, [5, 5])], { closed: true, people: ["和真"] })], progress);
  const names = (opts) => lineSections(views, opts).map((s) => s.lines.map((l) => l.name));
  assert.deepEqual(names({}), [["空", "新", "旧"]]);
  assert.deepEqual(names({ oldestFirst: true }), [["空", "旧", "新"]]);
  assert.deepEqual(names({ closed: true }), [["完"]]);
  assert.deepEqual(names({ query: "和真" }), [[], ["完"]]);
});

// ---- 伏笔 ----

const seed = (id, planted, closed = 0, more = {}) => ({ id, text: id, line_id: null, planted: { no: planted }, closed: closed ? { no: closed } : null, planned_close: null, closed_text: "", ...more });

test("伏笔三种状态，隔多久分三档", () => {
  assert.deepEqual([6, 7, 31, 32].map((no) => seedState(seed("a", 1, no), 42).tier), [0, 1, 1, 2]);
  assert.deepEqual(seedState(seed("a", 2, 0, { planned_close: { no: 50 } }), 42), { state: "planned", passed: 40 });
  assert.equal(seedState(seed("a", 2), 42).state, "open");
});

test("伏笔按埋在哪张卡分组，数按线筛过再数", () => {
  const cards = [{ id: "c1", chapters: [1, 20] }, { id: "c2", chapters: [21, 28] }, { id: "c3", chapters: null }];
  const seeds = [seed("后", 23), seed("甲", 2, 7, { line_id: "l1", closed_text: "窃盗" }), seed("乙", 6)];
  const all = seedGroups(seeds, cards);
  assert.deepEqual(all.groups.map((g) => [g.card.id, g.seeds.map((s) => s.id), g.open]), [["c1", ["甲", "乙"], 1], ["c2", ["后"], 1]]);
  assert.deepEqual(all.counts, { all: 3, open: 2, closed: 1 });
  assert.deepEqual(seedGroups(seeds, cards, { lineId: NO_LINE }).counts, { all: 2, open: 2, closed: 0 });
  assert.deepEqual(seedGroups(seeds, cards, { query: "窃盗" }).groups.flatMap((g) => g.seeds.map((s) => s.id)), ["甲"]);
  assert.equal(seedGroups([seed("x", 99)], cards).groups[0].card, null);
});

test("章号怎么认", () => {
  assert.deepEqual(["12", " １２ ", "第 12 章", "", null].map(chapterNumber), [12, 12, 12, 0, 0]);
  for (const bad of ["十二", "0", "-3", "1.5"]) assert.ok(Number.isNaN(chapterNumber(bad)), bad);
});

// ---- 正文 ----

const card = (id, nos, missing = []) => ({ type: "card", id, name: id, premise: "", chapters: nos.map((no) => ({ id: "ch" + no, no, card_no: no, title: "" })), missing });

test("没写的地方占一页，插在对的位置", () => {
  const pages = flattenToc([card("a", [1, 2, 5], [{ from: 3, to: 4 }, { from: 6, to: null }]), { type: "volume", id: "v", name: "卷", cards: [card("b", [], [{ from: null, to: null }])] }]);
  assert.deepEqual(pages.map((p) => p.key), ["ch1", "ch2", "gap:a:0", "ch5", "gap:a:1", "gap:b:0"]);
  assert.equal(pages[5].volume.id, "v");
  assert.deepEqual([2, 4, 5].map((i) => pageTitle(pages[i])), ["第 3–4 章 · 未写", "第 6 章起 · 未写", "未写"]);
});

test("读到哪：章删了回开头，没写的写出来了到那张卡最后", () => {
  const pages = flattenToc([card("a", [1, 2]), card("b", [3, 4])]);
  assert.deepEqual(["ch3", "没了", "", "gap:a:0", "gap:没了:0"].map((k) => pageIndex(pages, k)), [2, 0, 0, 1, 0]);
});

test("导出要说明缺哪几章；有说不清的就不列", () => {
  const toc = [card("a", [1], [{ from: 2, to: 3 }]), card("b", [6], [{ from: 4, to: 5 }])];
  assert.deepEqual(missingRanges(flattenToc(toc)), [[2, 5]]);
  assert.deepEqual(missingRanges(flattenToc([...toc, card("c", [], [{ from: null, to: null }])])), []);
});

test("目录右边的进度", () => {
  const text = (nos, missing) => progressText(cardProgress(card("a", nos, missing)));
  assert.equal(text([1, 2]), "2 章");
  assert.equal(text([1, 2], [{ from: 3, to: 6 }]), "2／6");
  assert.equal(text([1], [{ from: 2, to: null }]), "1 章 · 进行中");
  assert.equal(text([], [{ from: null, to: null }]), "未写");
});

test("分段记着在原文里的起点", () => {
  const body = "　　第一段。\n\n\n第二段。\r\n   \n第三段。";
  for (const p of paragraphs(body)) assert.equal(body.slice(p.offset, p.offset + p.text.length), p.text);
  assert.deepEqual(paragraphs(body).map((p) => p.text), ["第一段。", "第二段。", "第三段。"]);
});

// ---- 书架 ----

const now = new Date(2026, 11, 25, 9, 0);
const day = (d, m = 11, y = 2026) => new Date(y, m, d, 21, 40).toISOString();

test("上次打开写成人话", () => {
  const days = [day(25), day(24), day(23), day(19), day(18), day(12), day(11), day(1, 0, 2025), "坏的", null];
  assert.deepEqual(days.map((d) => whenText(d, { now })), ["今天", "昨天", "2 天前", "6 天前", "上周", "上周", "12 月 11 日", "2025 年 1 月 1 日", "", ""]);
  assert.equal(whenText(day(24), { now, detail: true }), "昨天 21:40");
});

test("打不开的书在列、排最后，不当头条，不进筛选", () => {
  const book = (id, last, more = {}) => ({ id, name: id, created: day(1), last_opened: day(last), where: null, chapters: 3, broken: null, ...more });
  const books = [book("坏", 25, { broken: { reason: "太旧" } }), book("甲", 20), book("乙", 24, { chapters: 0 })];
  const ids = (opts) => shownBooks(books, opts).map((b) => b.id);
  assert.deepEqual([ids(), ids({ filter: "blank" }), ids({ filter: "writing" })], [["乙", "甲", "坏"], ["乙"], ["甲"]]);
  assert.equal(latestBook(books).id, "乙");
  assert.equal(latestBook([books[0]]), null);
});

test("没起名的书不止一本才带日期；写到哪", () => {
  const a = { name: "", created: day(17) };
  assert.equal(bookName(a, [a]), "未命名");
  assert.equal(bookName(a, [a, { name: "" }]), "未命名 · 12 月 17 日");
  assert.equal(whereText({ where: { card: "卡", chapter_no: 14, chapter_title: "女神" } }, true), "卡 · 第 14 章「女神」");
  assert.equal(whereText({ where: null }), "还在定世界观");
});

// ---- 总览 ----

test("用量归成四段，加起来正好 100", () => {
  assert.deepEqual(usageShares({ world: 1, push: 1, audit: 0, write: 0, after: 1 }), [{ key: "world", share: 34 }, { key: "push", share: 33 }, { key: "write", share: 33 }]);
  assert.deepEqual(usageShares({}), []);
});

test("目录：折起的卷不列里面的；一行右边写什么", () => {
  const leaf = (id, state, chapters, planned_chapters) => ({ type: "card", id, state, chapters, planned_chapters });
  const tree = [leaf("a", "half", 14, 20), { type: "volume", id: "v", state: "half", chapters: 8, children: [leaf("b", "done", 5, 5), leaf("c", "none", 0, 0)] }];
  assert.deepEqual(storyRows(tree, new Set(["v"])).map((r) => r.node.id), ["a", "v"]);
  assert.deepEqual(storyCounts(tree), { volumes: 1, cards: 3 });
  assert.deepEqual(storyRows(tree, new Set()).map((r) => rowMeta(r.node)), ["14／20 章 · 进行中", "2 张故事卡 · 8 章 · 进行中", "5 章 · 已完成", "未写"]);
  assert.deepEqual([128000, 3200000, 320000000, 999, 0].map((n) => bigText(n).trim()), ["12.8 万", "320 万", "3.2 亿", "999", "0"]);
});
