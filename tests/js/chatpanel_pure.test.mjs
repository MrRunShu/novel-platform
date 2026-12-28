// 聊天栏里不碰页面的部分：几张卡谁排前面、AI 起草的卡交出去什么、时间和搜索片段的写法。
import assert from "node:assert/strict";
import test from "node:test";
import { newDraft, queueCards } from "../../frontend/js/chatpanel/cardQueue.js";
import { OWN, againNow, briefAnswer, briefLines, briefNames, briefWords, bringBack, carryOver, chapterAnswer, chapterRedo, finishAnswer, hasChoice, hasPick, modeOf, slotOf, stageAgain, stageAnswer, turnAnswer, turnRedo, writeLine } from "../../frontend/js/chatpanel/ideaEdits.js";
import { sessionSub, snippet } from "../../frontend/js/chatpanel/labels.js";
import { jobText } from "../../frontend/js/labels/base.js";

const ids = (cards) => cards.map((c) => c.id);
const card = (id, type) => ({ id, type });

test("出错最前，然后问题、确认、建议；同一档按来的先后；点名的那张排最前", () => {
  const cards = [card("b", "batch"), card("p", "proposal"), card("c", "confirm"), card("q1", "question"), card("e", "error"), card("q2", "question"), card("u", "stage_card")];
  assert.deepEqual(ids(queueCards(cards)), ["e", "q1", "q2", "c", "u", "b", "p"]);
  assert.deepEqual(ids(queueCards(cards, "p"))[0], "p");
  const late = { id: "late", type: "error", aside: true };
  assert.equal(ids(queueCards([late, ...cards])).at(-1), "late"); // 审核断了：不能把他正填着的卡顶下去
  assert.equal(cards[0].id, "b"); // 不动传进来的
});

// ---- AI 起草的四种卡：他动过什么 → 交出去的回答 ----

const stageDraft = (more = {}, body = {}) => ({
  id: "d1", kind: "stage", no: 2, stage: null, said: [], names: {},
  body: { name: "营地", situation: "没住处", goal: "活下来", pace: "紧凑", ending: "", refs: ["seed:a"], turns: [{ text: "老天", chapter_id: null }, { text: "第二个", chapter_id: null }], last_after: "有了把剑", last_ending: "保住了命", last_outcome: "办成了，但有代价", given: [], ...body },
  ...more,
});
const chapterDraft = (more = {}, body = {}) => ({
  id: "d1", kind: "chapter", no: 5, stage: { id: "z", goal: "活下来" }, said: [], names: {},
  body: { ideas: ["一", "二", "三"].map((text, i) => ({ text, kinds: ["麻烦"], viewpoint: "", why: "", uses: [], advance: false, ends_stage: i === 2 })), turn: "被人认出来", given: [], ...body },
  ...more,
});
const turnDraft = (more = {}) => ({ id: "d1", kind: "turn", no: 5, stage: null, said: [], names: {}, body: { what: "撞上一队兵", options: [{ text: "跑", effect: "丢了东西" }, { text: "躲", effect: "饿一晚" }], names: [], turn: "", points: [] }, ...more });
const briefDraft = (more = {}, body = {}) => ({
  id: "d1", kind: "brief", no: 5, stage: { id: "z", goal: "活下来" }, said: [], names: {},
  body: { lines: [{ id: "1", text: "天亮了。", by: "ai" }, { id: "2", text: "路上碰见另一个领主。", by: "author" }, { id: "3", text: "来的人叫顾长川。", by: "ai" }], names: [{ name: "顾长川", what: "东边的领主", said: "另一个领主" }], weight: "着重写见面。", weight_by: "ai", stop: "门口", ends_stage: false, goal: "", split: null, changed: [], ...body },
  ...more,
});
const cardOf = (draft) => ({ id: `idea:${draft.id}`, card_id: "c", draft });

test("阶段卡：只交改过的格子；改回原样不算；空着的转折点不交", () => {
  const draft = stageDraft();
  const edits = newDraft(cardOf(draft));
  assert.deepEqual(stageAnswer(draft, edits), { key: "yes", body: {} });
  edits.cells = { goal: "有口饭吃 ", name: "营地", turns: [{ text: "老天", chapter_id: null }, { text: " ", chapter_id: null }], last_after: "断了一只手" };
  assert.deepEqual(stageAnswer(draft, edits).body, { goal: "有口饭吃", turns: [{ text: "老天", chapter_id: null }], last_after: "断了一只手" });
  assert.deepEqual(finishAnswer(draft, edits).body, { finish: true, last_after: "断了一只手" }); // 结束：只带上一段的
  // 上一段怎么收的尾、四种结果不给他看，也就不会交上去：后端照草稿上原来的存
  assert.deepEqual(finishAnswer(draft, newDraft(cardOf(draft))).body, { finish: true });
});

test("阶段卡重来、换一个转折点：他写过的格子不盖；换掉的是头一个；用过的意见清掉", () => {
  const edits = { ...newDraft(cardOf(stageDraft())), cells: { goal: "有口饭吃", turns: [{ text: "老天" }, { text: "他改的第二个" }] }, opinion: "太赶了" };
  const next = stageDraft({ id: "d2" }, { goal: "AI 新写的", turns: [{ text: "新的" }, { text: "第二个" }] });
  const turned = carryOver({ ...edits, asked: { key: "turn", text: "" } }, cardOf(next));
  assert.deepEqual([turned.of, turned.cells.goal, turned.cells.turns.map((t) => t.text), turned.opinion], ["d2", "有口饭吃", ["新的", "他改的第二个"], "太赶了"]);
  const redone = carryOver({ ...edits, asked: { key: "redo", text: "太赶了" } }, cardOf(next));
  assert.deepEqual([redone.cells.goal, redone.opinion], ["有口饭吃", ""]);
});

test("这一章写什么：挑几条、改字、自己写、写转折点、改目标，都一起交", () => {
  const draft = chapterDraft();
  const edits = newDraft(cardOf(draft));
  assert.equal(hasPick(draft, edits), false);
  Object.assign(edits, { on: { 1: true, 3: true, 2: false }, texts: { 1: "一改", 3: "三" } });
  assert.deepEqual(chapterAnswer(draft, edits).body, { picked: [{ n: 1, text: "一改" }, { n: 3 }] });
  Object.assign(edits, { on: {}, own: " 去河边 ", turn: true, goal: "换个目标" });
  assert.deepEqual(chapterAnswer(draft, edits).body, { picked: [], own: "去河边", turn: true, goal: "换个目标" });
  assert.equal(hasPick(draft, edits), true);
});

test("换一批：勾着的带着改过的字留下，还勾着；自己写的一条还在；意见用过就清", () => {
  const draft = chapterDraft();
  const edits = { ...newDraft(cardOf(draft)), on: { 2: true }, texts: { 1: "没勾的改了", 2: "二改" }, own: "去河边", opinion: "别打架 ", goal: "换个目标" };
  const asked = chapterRedo(draft, edits);
  // 他改过、还没交的也带上，AI 看得到
  assert.deepEqual(asked, { key: "redo", text: "别打架", keep: [{ n: 2, text: "二改" }], body: { picked: [{ n: 2, text: "二改" }], own: "去河边", goal: "换个目标" } });
  // 有几条没补上时，留着的那条会往前挪：第几条、怎么勾的照新的一份说的
  const now = carryOver({ ...edits, asked }, cardOf(chapterDraft({ id: "d2" }, { picked: [{ n: 1 }], own: "去河边", goal: "换个目标" })));
  assert.deepEqual([now.on, now.texts, now.own, now.goal, now.opinion], [{ 1: true }, {}, "去河边", "换个目标", ""]);
  // 不是他点的（在聊天里说了一句，AI 重出了一份）：勾的对不上了，写的字还在
  const other = carryOver(edits, cardOf(chapterDraft({ id: "d3" })));
  assert.deepEqual([other.on, other.own, other.opinion], [{}, "去河边", "别打架 "]);
});

test("转折点：选一种只交改过的字；选了自己写的就交自己写的", () => {
  const draft = turnDraft();
  const edits = newDraft(cardOf(draft));
  assert.equal(hasChoice(edits), false);
  Object.assign(edits, { pick: 2, effects: { 2: "饿两晚" }, own: "写过又没选" });
  assert.deepEqual(turnAnswer(draft, edits).body, { pick: { n: 2, effect: "饿两晚" } });
  Object.assign(edits, { pick: OWN, what: "撞上两队兵" });
  assert.deepEqual(turnAnswer(draft, edits).body, { what: "撞上两队兵", own: "写过又没选" });
  assert.equal(hasChoice({ ...edits, own: " " }), false);
});

test("从转折点退回来：先前挑的、改过的字、自己写的、改过的目标都照着填上，再交上去是一样的", () => {
  const back = { picked: [{ n: 1, text: "一改" }, { n: 3 }], own: "去河边", goal: "换个目标" };
  const draft = chapterDraft({}, back);
  const edits = newDraft(cardOf(draft));
  assert.deepEqual([edits.on, edits.own, edits.goal], [{ 1: true, 3: true }, "去河边", "换个目标"]);
  assert.deepEqual(chapterAnswer(draft, edits).body, back);
  assert.equal(newDraft(cardOf(chapterDraft({}, { goal: "" }))).goal, null); // 空串是没改过
});

test("撤销「定下」以后摆回来的转折点：先前选的、自己写的都照着填上", () => {
  const back = (more) => {
    const draft = turnDraft();
    Object.assign(draft.body, more);
    const edits = newDraft(cardOf(draft));
    return [edits.pick, edits.own, turnAnswer(draft, edits).body];
  };
  assert.deepEqual(back({ pick: 2, own: "" }), [2, "", { pick: { n: 2 } }]);
  assert.deepEqual(back({ pick: null, own: "装死" }), [OWN, "装死", { own: "装死" }]);
  assert.deepEqual(back({ pick: null, own: "" }), [0, "", {}]);
});

test("空框和三条主意是一张卡的两边：没有主意就是自己写；写转折点的勾退回来还在", () => {
  const blank = chapterDraft({}, { ideas: [], write_turn: true });
  assert.equal(modeOf(blank, newDraft(cardOf(blank))), OWN);
  assert.deepEqual(chapterAnswer(blank, newDraft(cardOf(blank))).body, { picked: [], turn: true });
  const ideas = chapterDraft();
  assert.deepEqual([modeOf(ideas, newDraft(cardOf(ideas))), modeOf(ideas, { mode: OWN })], ["ideas", OWN]);
});

test("给他看的那段话：改名跟着变，改过的那句不算 AI 的；没动过的不交", () => {
  const draft = briefDraft();
  const edits = newDraft(cardOf(draft));
  assert.deepEqual(briefAnswer(draft, edits), { key: "yes", body: {} });
  edits.renamed["顾长川"] = "沈砚";
  assert.equal(briefLines(draft, edits)[2].text, "来的人叫沈砚。");
  writeLine(draft, edits, "3", "来的人叫沈砚，没带兵。"); // 换过名字以后再改字：交上去是原来的名字，后台一起换
  assert.deepEqual(briefLines(draft, edits).map((x) => x.ai), [true, false, false]);
  edits.gone["1"] = true;
  assert.deepEqual(briefAnswer(draft, edits).body, { lines: [{ id: "2" }, { id: "3", text: "来的人叫顾长川，没带兵。" }], names: [{ name: "顾长川", to: "沈砚" }] });
  edits.renamed["顾长川"] = "顾安"; // 再改一次名，改过字的那句也跟着变
  assert.equal(briefLines(draft, edits)[1].text, "来的人叫顾安，没带兵。");
});

test("不要名字：写成他原来的说法，没说过就写那是什么人；那一句去掉了，名字也不列", () => {
  const draft = briefDraft();
  const edits = { ...newDraft(cardOf(draft)), refused: { 顾长川: true } };
  assert.equal(briefLines(draft, edits)[2].text, "来的人叫另一个领主。");
  assert.deepEqual(briefAnswer(draft, edits).body, { names: [{ name: "顾长川", to: "" }] });
  draft.body.names[0].said = "";
  assert.equal(briefLines(draft, edits)[2].text, "来的人叫东边的领主。");
  assert.deepEqual(briefNames(draft, { ...edits, gone: { 3: true } }), []);
});

test("退回上一步：亲手改的字接到上一步里；勾的那条里有原句就换那条，没有就接在自己写的后面", () => {
  const draft = briefDraft();
  const edits = { ...newDraft(cardOf(draft)), texts: { 2: "桥上碰见另一个领主。" }, weight: "洞里细写。" };
  const words = briefWords(draft, edits);
  const own = chapterDraft({}, { ideas: [], own: "路上碰见另一个领主。" });
  assert.equal(bringBack(cardOf(own), words).own, "桥上碰见另一个领主。洞里细写。");
  const ideas = chapterDraft({}, { picked: [{ n: 1, text: "路上碰见另一个领主。" }] });
  const back = bringBack(cardOf(ideas), words);
  assert.deepEqual([back.texts, back.own], [{ 1: "桥上碰见另一个领主。" }, "洞里细写。"]);
  assert.equal(bringBack(cardOf(turnDraft()), words), null);
});

test("照现在的重写：不带意见，改过的照样带上；打到一半的那句留着", () => {
  const draft = stageDraft();
  const edits = { ...newDraft(cardOf(draft)), cells: { pace: "平稳" }, opinion: "太赶了" };
  const asked = againNow(draft, edits);
  assert.deepEqual(asked, { key: "redo", text: "", body: { pace: "平稳" } });
  assert.equal(carryOver({ ...edits, asked }, cardOf(stageDraft({ id: "d2" }))).opinion, "太赶了");
});

test("转折点重来：改过的一起带上", () => {
  const turn = turnDraft();
  assert.deepEqual(turnRedo(turn, { ...newDraft(cardOf(turn)), what: "撞上两队兵", opinion: "别太惨 " }), { key: "redo", text: "别太惨", body: { what: "撞上两队兵" } });
});

test("阶段卡重来、换一个转折点：他改过、还没交的格子也带上；意见只跟着重来", () => {
  const draft = stageDraft();
  const edits = { ...newDraft(cardOf(draft)), cells: { pace: "平稳" }, opinion: "太赶了" };
  assert.deepEqual(stageAgain(draft, edits, "redo"), { key: "redo", text: "太赶了", body: { pace: "平稳" } });
  assert.deepEqual(stageAgain(draft, edits, "turn"), { key: "turn", text: "", body: { pace: "平稳" } });
});

test("打的字记在哪：同一件事换了几稿、删了前面一章号变了，还是一处；给阶段加的转折点是另一处", () => {
  assert.equal(slotOf(cardOf(chapterDraft())), slotOf(cardOf(chapterDraft({ id: "d9" }))));
  assert.equal(slotOf(cardOf(chapterDraft())), slotOf(cardOf(chapterDraft({ no: 4 }))));
  assert.notEqual(slotOf(cardOf(chapterDraft())), slotOf(cardOf(turnDraft())));
  assert.notEqual(slotOf(cardOf(stageDraft())), slotOf(cardOf(stageDraft({ stage: { id: "z" } }))));
  assert.equal(slotOf({ id: "ask:1" }), "ask:1");
});

test("对话列表的时间", () => {
  const now = new Date(2026, 11, 25, 9, 0);
  const at = (...d) => sessionSub({ last_used: new Date(...d).toISOString(), started_on: "card:c1" }, now);
  assert.equal(at(2026, 11, 25, 8, 55), "刚刚 · 故事卡页");
  assert.equal(at(2026, 11, 25, 1, 0), "今天 · 故事卡页");
  assert.equal(at(2026, 11, 24, 23, 59), "昨天 · 故事卡页");
  assert.equal(at(2026, 11, 3), "12 月 3 日 · 故事卡页");
});

test("搜索片段一定带着命中的词", () => {
  const text = "甲".repeat(100) + "Zell" + "乙".repeat(100);
  assert.match(snippet(text, "zell"), /^…甲+Zell乙+…$/);
  assert.equal(snippet("短句", "短"), "短句");
});

test("进度行", () => {
  assert.equal(jobText({ kind: "push", n: 5, phase: "event" }), "第 5 步 · 正在构思变故");
  assert.equal(jobText({ kind: "notes", n: 3 }), "正在按 3 条意见修改");
});
