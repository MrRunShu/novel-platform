// 聊天栏里不碰页面的部分：几张卡谁排前面、还剩几件、开推缺什么、时间和搜索片段的写法。
import assert from "node:assert/strict";
import test from "node:test";
import { countCards, newDraft, pushMissing, queueCards } from "../../frontend/js/chatpanel/cardQueue.js";
import { sessionSub, snippet } from "../../frontend/js/chatpanel/labels.js";
import { jobText } from "../../frontend/js/labels/base.js";

const ids = (cards) => cards.map((c) => c.id);
const card = (id, type) => ({ id, type });

test("出错最前，然后问题、确认、建议；同一档按来的先后；点名的那张排最前", () => {
  const cards = [card("b", "batch"), card("p", "proposal"), card("c", "confirm"), card("q1", "question"), card("e", "error"), card("q2", "question"), card("u", "push")];
  assert.deepEqual(ids(queueCards(cards)), ["e", "q1", "q2", "c", "u", "b", "p"]);
  assert.deepEqual(ids(queueCards(cards, "p"))[0], "p");
  assert.equal(cards[0].id, "b"); // 不动传进来的
});

test("批量卡一样算一件", () => {
  const batch = { id: "b", type: "batch", groups: [{ items: [{}, {}] }, { items: [{}] }] };
  assert.equal(countCards([batch, card("q", "question")]), 4);
  assert.equal(countCards([]), 0);
});

test("开推缺一样就说是哪一样", () => {
  const c = { type: "push", push: { origin: "起", ending: "终", needs_pace: true } };
  const p = newDraft(c).push;
  assert.equal(pushMissing(c, p), "pace");
  assert.equal(pushMissing(c, { ...p, pace: "light" }), "");
  assert.equal(pushMissing(c, { ...p, pace: "light", origin: " " }), "origin");
  assert.equal(pushMissing(c, { ...p, pace: "light", ending: "" }), "ending");
  for (const steps of ["", 0, 1.5]) assert.equal(pushMissing(c, { ...p, pace: "light", until: "steps", steps }), "steps");
  assert.equal(pushMissing(c, { ...p, pace: "light", until: "event" }), "stopAt");
  assert.equal(pushMissing(c, { ...p, pace: "light", until: "event", stop_at: "营地被灭" }), "");
  assert.equal(pushMissing({ push: {} }, p), ""); // 不是第一次推，不问节奏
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
