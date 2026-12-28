// 故事卡页不碰页面的纯函数：章节清单怎么分组、这一章写什么那一行、待处理的一条一条、改前改后配到哪一段、出场的人和伏笔。
// 单独跑：node --test tests/js/cardpage_pure.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { castOf, changedParagraphs, chapterGroups, countWords, inboxRows, marksOf, paragraphs, pointsOf, revisionsOn, seedsOf } from "../../frontend/js/cardpage/model.js";
import { ALL, firstStage, placeItems, settledOf, sortReviews, stageRows, viewOf } from "../../frontend/js/cardpage/reviewModel.js";
import { doingOf, failureOf, needsCard, roundOf, skippedIn, titleOf } from "../../frontend/js/review/model.js";
import { circled, jobText } from "../../frontend/js/labels/base.js";

const chapter = (no, stageId, more = {}) => ({ id: "c" + no, no, stageId, state: "done", title: "章" + no, rise: false, turning: false, kinds: [], bare: false, asides: [], people: [], ...more });
const storyOf = (chapters, stages) => ({ chapters, stages: stages.map((id, i) => ({ id, no: i + 1, name: id })) });
const many = (n, stageId, from = 1) => Array.from({ length: n }, (_, i) => chapter(from + i, stageId));

test("编号：圆圈数字到 ⑳，之后写数字", () => {
  assert.deepEqual([1, 9, 10, 20, 21].map(circled), ["①", "⑨", "⑩", "⑳", "21"]);
});

test("章节清单：一个阶段一组，刚定的阶段没有章也列出来；没归进阶段的自成一组排最前", () => {
  const groups = chapterGroups(storyOf([chapter(1, null), chapter(2, "a"), chapter(3, "a")], ["a", "b"]));
  assert.deepEqual(groups.map((g) => [g.id, g.stage?.name, g.from, g.to, g.chapters.length, g.last]), [["", undefined, 1, 1, 1, false], ["a", "a", 2, 3, 2, false], ["b", "b", undefined, undefined, 0, true]]);
  assert.deepEqual(chapterGroups(storyOf([], [])), []);
});

test("章节清单：30 章以内全摊开；再多，前面的阶段先收着", () => {
  const folded = (chapters) => chapterGroups(storyOf(chapters, ["a", "b"])).map((g) => g.folded);
  assert.deepEqual(folded(many(30, "a")), [false, false]);
  assert.deepEqual(folded([...many(30, "a"), chapter(31, "b")]), [true, false]);
});

test("一章右边的记号：往目标走了一步，加上挂着的几种，重复的只留一个", () => {
  assert.deepEqual(marksOf(chapter(1, "a", { rise: true, asides: [{ kinds: ["关系", "麻烦"] }, { kinds: ["关系"] }] })), ["阶段目标", "关系", "麻烦"]);
  assert.deepEqual(marksOf(chapter(1, "a")), []);
});

test("「这一章写什么」那一行：推进了目标、是转折点的写章名；平淡的一章只写插曲；他人视角写明是谁", () => {
  const asides = [{ text: "派人打听他", kinds: ["他人视角"], viewpoint: "苏清月" }, { text: "吃饭", kinds: ["日常"] }, { text: "第三条", kinds: ["日常"] }];
  assert.deepEqual(pointsOf(chapter(1, "a", { rise: true, asides })).map((p) => p.text), ["章1", "派人打听他", "吃饭"]);
  assert.deepEqual(pointsOf(chapter(1, "a", { bare: true, asides })).map((p) => p.tags[0]), [{ kind: "他人视角", text: "苏清月视角" }, { kind: "日常", text: "" }]);
  assert.deepEqual(pointsOf(chapter(1, "a", { turning: true })), [{ text: "章1", turning: true, tags: [] }]);
  assert.deepEqual(pointsOf(chapter(1, "a", { asides })).map((p) => p.text), ["章1", "派人打听他", "吃饭"]); // 他自己写的那件没有种类，也不能丢
  assert.deepEqual(pointsOf(chapter(1, "a", { rise: true, kinds: ["麻烦"] }))[0].tags.map((t) => t.kind), ["阶段目标", "麻烦"]);
  assert.deepEqual(pointsOf(chapter(1, "a")).map((p) => p.text), ["章1"]);
  assert.deepEqual(pointsOf(chapter(1, "a", { turning: true, point: "他撞上一队兵" })).map((p) => p.text), ["他撞上一队兵"]); // 知道出了什么事，就不重复章名
});

test("正文拆成段：空一行才算一段，和后端一样；字数不算空白", () => {
  assert.deepEqual(paragraphs("一\n还是一\n\n\n二\r\n\r\n三"), ["一\n还是一", "二", "三"]);
  assert.deepEqual(paragraphs(""), []);
  assert.equal(countWords("一 二\n\n三"), 3);
});

test("整章改字：只交改过的几段，带着原文；清空的一段是删掉", () => {
  assert.deepEqual(changedParagraphs(["一", "二", "三"], ["一 ", "两", ""]), [{ index: 1, before: "二", value: "两" }, { index: 2, before: "三", value: "" }]);
});

test("改好的几段：照原文认是第几段；认不出的不摆", () => {
  const edit = { id: "c3:1", chapter_id: "c3", index: 1, before: "二", after: "两", why: "压短了" };
  const item = { id: "rework:1", edits: [edit, { ...edit, chapter_id: "c4" }, { ...edit, index: 0 }] }; // 别的章的、那一段后来又变了的不配
  assert.deepEqual([...revisionsOn(["一", "二"], [{ id: "issue:1" }, item], "c3")], [[1, { itemId: "rework:1", edit }]]);
});

const rowOf = (item) => inboxRows([{ id: "x", kind: "decision", title: "标题", ...item }])[0];
test("待处理：一批新内容是一条，里面逐样能勾；建议排最后", () => {
  const groups = [{ kind: "setting", items: [{ id: "a", name: "甲" }, { id: "b", name: "乙" }] }];
  const rows = inboxRows([{ id: "t", kind: "tip", type: "question", title: "建议", options: [] }, { id: "n", kind: "new", type: "batch", title: "2 样", groups }]);
  assert.deepEqual(rows.map((r) => [r.id, r.groups, r.buttons]), [["n", groups, []], ["t", null, []]]);
});

test("待处理的按钮：和聊天里那张卡同一套回答；要细看、要填的只负责去右边展开", () => {
  const keys = (item) => rowOf(item).buttons.map((b) => b.key);
  assert.deepEqual(keys({ kind: "error", type: "error", more: [{ key: "no", text: "不用了" }] }), ["yes", "no"]);
  assert.deepEqual(keys({ kind: "error", type: "error", no: "不记了" }), ["yes", "no"]);
  assert.deepEqual(keys({ type: "proposal" }), ["yes", "no"]);
  for (const type of ["confirm", "chapter_ideas", "template"]) assert.deepEqual(keys({ type }), ["open"]);
  // 查出的问题：每个办法一个按钮；只剩「忽略」时不把它画成主按钮
  const options = [{ key: "fix", text: "解决" }, { key: "ignore", text: "忽略" }];
  assert.deepEqual(rowOf({ kind: "issue", type: "question", options }).buttons.map((b) => [b.key, b.primary]), [["fix", true], ["ignore", false]]);
  assert.equal(rowOf({ kind: "tip", type: "question", options: options.slice(1) }).buttons[0].primary, false);
  // 要他选走向的：当场列出来选
  assert.deepEqual([rowOf({ type: "question", options }).ways.length, keys({ type: "question", options })], [2, []]);
});

test("出场的人：主角第一，出场多的在前，记着最近第几章；只数写完的章；世界观里删掉的认得出", () => {
  const who = (name) => ({ ref: "person:" + name, name });
  const chapters = [chapter(1, "a", { people: [who("乙"), who("甲")] }), chapter(4, "a", { people: [who("乙")] }), chapter(5, "a", { people: [who("乙")], state: "writing" })];
  const world = { people: [{ id: "甲", name: "甲", tier: "lead", one: "主角" }] };
  assert.deepEqual(castOf(chapters, world).map((p) => [p.name, p.times, p.last, p.tier, p.known]), [["甲", 1, 1, "lead", true], ["乙", 2, 4, "", false]]);
  assert.deepEqual(castOf([], null), []);
});

test("伏笔：只列这张卡的章里埋下的；收没收看收在哪一章，打算收的不算收了", () => {
  const seed = (id, chapterId, more = {}) => ({ id, text: id, planted: { chapter_id: chapterId, no: 1 }, planned_close: null, closed: null, closed_text: "", ...more });
  const found = seedsOf([chapter(1, "a")], [seed("s1", "c1"), seed("s2", "别的章"), seed("s3", "c1", { closed: { chapter_id: "c9", no: 9 } }), seed("s4", "c1", { planned_close: { chapter_id: "c8", no: 8 }, closed_text: "打算" })]);
  assert.deepEqual(found.map((s) => [s.id, s.closed, s.closedNo]), [["s1", false, 0], ["s3", true, 9], ["s4", false, 0]]);
});

test("正在干的活：每一种都有话说，不认识的种类也不出错", () => {
  assert.equal(jobText({ kind: "outline", act: "chapter" }), "正在想这一章写什么");
  assert.equal(jobText({ kind: "以后新加的", phase: "writing" }), "AI 正在处理 · 正在写正文");
});

// ---- 审核页签 ----

const STAGES = [{ id: "a", no: 1, name: "甲" }, { id: "b", no: 2, name: "乙" }];
const ROUTE = { chapters: [{ id: "c1", stage_id: "a" }, { id: "c2", stage_id: "b" }], steps: [{ id: "s2", stage_id: "b" }], stages: STAGES };
const review = (id, stage, more = {}) => ({ id, stage_id: stage, state: "done", opinions: [], ideas: [], chapters: [], ...more });
const issue = (id, more = {}) => ({ id, kind: "issue", ...more });

test("审核：审出来的跟着那一次走，别的看说的是哪一章、哪件事；说不上的只在「全部阶段」", () => {
  const items = [issue("issue:1", { review: "r1", link: "chapter:c2" }), issue("issue:2", { link: "chapter:c2" }), issue("ask:3", { link: "step:s2" }), { id: "pending:4", kind: "new", link: "card:k" }, { id: "job:j", kind: "error" }];
  const slot = { id: "j", state: "failed", error: "断了", detail: { item: "issue:1" } };
  const placed = placeItems(items, { reviews: [review("r1", "a")], route: ROUTE, slot });
  assert.deepEqual(placed.map((x) => [x.review, x.stageId]), [["r1", "a"], ["", "b"], ["", "b"], ["", ""], ["r1", "a"]]);
  assert.deepEqual(stageRows(STAGES, placed, [review("r1", "a", { state: "running" })]).map((s) => [s.todo, s.times, s.running]), [[2, 0, true], [2, 0, false]]);
  assert.equal(viewOf(ALL, placed, [review("r1", "a")]).items.length, 5);
  const book = { ...items[3], id: "pending:5", whole: true }; // 整本书的：只在「全部阶段」里另成一组，不混进这张卡的
  const all = viewOf(ALL, placeItems([...items, book], { reviews: [review("r1", "a")], route: ROUTE, slot }), [review("r1", "a")]);
  assert.deepEqual([all.items.length, all.loose.length, all.homeless.map((x) => x.id), all.whole.map((x) => x.id)], [5, 2, ["pending:4"], ["pending:5"]]);
  assert.deepEqual(viewOf("a", placed, [review("r1", "a"), review("r2", "a")]).batches.map((b) => [b.review.id, b.items.length]), [["r2", 0], ["r1", 2]]);
  assert.equal(failureOf("issue:1", slot), "没做成：断了");
  assert.equal(failureOf("issue:2", slot), "");
});

test("审核：没点过时先看哪一段", () => {
  const first = (items, reviews, wanted) => firstStage(STAGES, placeItems(items, { reviews, route: ROUTE, slot: null }), reviews, wanted);
  assert.equal(first([], []), "b"); // 什么都没有：眼下这一段
  assert.equal(first([issue("1", { link: "chapter:c1" })], []), "a");
  assert.equal(first([{ id: "p", kind: "new" }], [review("r", "b")]), ALL); // 说不上归哪段的，得看得到
  assert.equal(first([issue("1", { link: "chapter:c1" })], [review("r", "b", { state: "running" })]), "b");
  assert.equal(first([], [review("r1", "a"), review("r2", "b")], "r1"), "a");
  assert.equal(first([], [review("r", null)]), ALL); // 没画图的卡
});

test("审核：处理过的留着翻；点了解决、还没看过改前改后的不算完", () => {
  const one = review("r", "a", { opinions: ["open", "open", "open", "line"].map((state, i) => ({ id: String(i), text: "", how: "", state })), ideas: [{ id: "x", state: "gone" }, { id: "y", state: "open" }] });
  assert.deepEqual(settledOf(one, new Set(["issue:0"]), [{ issue_id: "1" }]).map((x) => [x.id, x.state]), [["1", "fixing"], ["2", "fixed"], ["3", "line"], ["x", "gone"]]);
});

test("审核：第几轮只往前走；通读写整段，改字写哪一章，不写查到第几章", () => {
  const chapters = [{ id: "c1", no: 25 }, { id: "c2", no: 26 }];
  const steps = [["checking", 0], ["revising", 0], ["revising", 1], ["checking", 1], ["revising", 1], ["revising", 2], ["checking", 3]];
  assert.deepEqual(steps.map(([step, round]) => roundOf("一次", { step, round })), [1, 1, 1, 2, 2, 2, 3]);
  assert.equal(doingOf({ step: "checking", chapters }), "正在通读第 25～26 章");
  assert.equal(doingOf({ step: "revising", at: "c2", chapters }), "正在改第 26 章");
  assert.equal(doingOf({ step: "revising", at: "删了的", chapters }), "正在改字");
  assert.equal(titleOf({ chapters: [] }), "审过的几章已经删了");
});

test("审核：没审完的不算审过；升级以前写的不是一次审核；重写过、这次跳过的还算没审", () => {
  const chapters = (...nos) => nos.map((no) => ({ id: "c" + no, no, title: "" }));
  const route = { ...ROUTE, chapters: [1, 2, 3, 4].map((no) => ({ id: "c" + no, stage_id: no < 3 ? "a" : "b", status: no < 4 ? "done" : "planned" })) };
  const all = [{ id: "old", why: "old", chapters: chapters(1) }, review("r1", "b", { chapters: chapters(2, 3), skipped: [{ chapter_id: "c3", no: 3, title: "" }] })];
  const { reviews, old, fresh } = sortReviews(all, route);
  assert.deepEqual([reviews.map((r) => r.id), [...old], fresh], [["r1"], ["c1"], ["c3"]]);
  const rows = (...states) => stageRows(STAGES, [], states.map((state, i) => review("r" + i, "a", { state })))[0];
  assert.deepEqual([rows("stopped"), rows("done", "interrupted"), rows("failed", "done")].map((s) => [s.times, s.unfinished]), [[0, true], [1, true], [1, false]]);
});

test("审核：几章不连着就照实写；重写过没看的说一声", () => {
  const nos = (...list) => list.map((no) => ({ id: String(no), no }));
  assert.equal(titleOf({ chapters: nos(17, 19, 20, 21) }), "第 17、19～21 章的审核");
  assert.equal(skippedIn({ skipped: nos(4) }), "第 4 章重写过，这次没看");
  assert.equal(skippedIn({}), "");
});

test("审核：这张卡正写着时，哪些回答要等", () => {
  const idea = (op, merged = null) => ({ id: "map:1", idea: { op, merged } });
  assert.deepEqual([needsCard({ id: "issue:1" }, "fix"), needsCard({ id: "issue:1" }, "line"), needsCard({ id: "rework:1" }, "yes"), needsCard({ id: "job:1" }, "yes")], [true, false, true, false]);
  assert.deepEqual([needsCard(idea("drop"), "yes"), needsCard(idea("merge"), "yes"), needsCard(idea("merge", {}), "yes"), needsCard(idea("add"), "ignore")], [true, false, true, false]);
});
