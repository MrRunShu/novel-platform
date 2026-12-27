// 故事卡页不碰页面的纯函数：章节清单怎么分组、这一章写什么那一行、待处理的一条一条、改前改后配到哪一段、出场的人和伏笔。
// 单独跑：node --test tests/js/cardpage_pure.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { castOf, changedParagraphs, chapterGroups, countWords, inboxRows, marksOf, paragraphs, pointsOf, revisionsOn, seedsOf } from "../../frontend/js/cardpage/model.js";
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
  const item = { id: "rework:1", diff: [{ name: "第 3 章：压短了", before: "二", after: "两" }, { name: "第 3 章：别的", before: "别的章的", after: "x" }] };
  assert.deepEqual([...revisionsOn(["一", "二"], [{ id: "issue:1" }, item])], [[1, { id: "rework:1", after: "两", why: "压短了", count: 2 }]]);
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
