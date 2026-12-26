// 取数层的纯函数：后端给的几份 → 页面要的样子。node --test 跑，由 tests/test_frontend_js.py 带起来。
import assert from "node:assert/strict";
import test from "node:test";
import { toInbox } from "../../frontend/js/book/cardInbox.js";
import { replaceParagraph, stepBody, toCardPage, toChapterDetail } from "../../frontend/js/book/cardShapes.js";
import { toOpeningCards } from "../../frontend/js/book/openingInbox.js";
import { toOverview, toTree, withJobs } from "../../frontend/js/book/shapes.js";

const step = (id, n, more = {}) => ({ id, n, stage_id: "z", event: "", choice: "绕路", options: [], done: true, result: "过去了", situation: "", situation_good: null, uses: [], new: [], ...more });
const chapter = (id, no, status, stepIds = [], more = {}) => ({ id, no, title: "", story: "", status, step_ids: stepIds, out_of_date: false, ...more });
const parts = (more = {}) => ({
  card: { id: "c", title: "卡", core: "梗概" },
  route: { stages: [], steps: [], chapters: [], affected: {}, issues: [], ...more.route },
  push: { aims: { opening: "", endpoint: "", pace: "" }, run: null, ...more.push },
  plan: more.plan || null,
});
const around = { nodes: [{ id: "a" }, { id: "c" }, { id: "b" }], bookName: "书", job: null };

test("改一段：对得上才换，别的段一个字不动；空行怎么隔都认得", () => {
  const body = "第一段。\n\n  第二段。\n第三段。\n";
  assert.equal(replaceParagraph(body, 1, "第二段。", "新的。"), "第一段。\n\n新的。\n第三段。\n");
  assert.throws(() => replaceParagraph(body, 1, "以前的第二段。", "新的。"), /别处改过/);
  assert.throws(() => replaceParagraph(body, 9, "第二段。", "新的。"), /别处改过/);
});

test("步的结果：没推出来是空；新情况分好坏；改的时候反着写回去", () => {
  const route = { steps: [step("s1", 1), step("s2", 2, { done: null }), step("s3", 3, { situation: "下雨了", situation_good: false })] };
  const { steps } = toCardPage(parts({ route }), around);
  assert.deepEqual(steps.map((s) => s.result), [{ ok: true, text: "过去了", tone: null, extra: "" }, null, { ok: true, text: "过去了", tone: "bad", extra: "下雨了" }]);
  assert.deepEqual(stepBody("result", steps[2].result), { done: true, result: "过去了", situation: "下雨了", situation_good: false });
  assert.deepEqual(stepBody("extraText", "晴了"), { situation: "晴了" });
});

test("一步写没写：没分章是 null；它的几章都写完才算写了", () => {
  const steps = [step("s1", 1), step("s2", 2)];
  assert.deepEqual(toCardPage(parts({ route: { steps } }), around).steps.map((s) => s.written), [null, null]);
  const chapters = [chapter("c1", 1, "done", ["s1", "s2"]), chapter("c2", 2, "partial", ["s2"])];
  const page = toCardPage(parts({ route: { steps, chapters } }), around);
  assert.deepEqual(page.steps.map((s) => s.written), [true, false]);
  assert.equal(page.card.phase, "writing");
  assert.deepEqual([page.card.prevId, page.card.nextId], ["a", "b"]);
});

test("正在写的那一章显示逐字来的；写完、看别的章，用库里的", () => {
  const material = { needs: [], withheld: [], techniques: [], materials: [] };
  const job = { id: "j", kind: "write", state: "running", step: "writing", detail: { chapter_id: "c1" } };
  const saved = { id: "c1", status: "partial", body: "存下的" };
  const live = { chapter_id: "c1", text: "存下的，又多了几个字" };
  assert.equal(toChapterDetail(saved, material, job, live).text, live.text);
  assert.equal(toChapterDetail(saved, material, job, live).process.phase, "writing");
  assert.equal(toChapterDetail({ ...saved, id: "c2" }, material, job, live).text, "存下的");
  const after = toChapterDetail(saved, material, { ...job, state: "stopped" }, undefined);
  assert.deepEqual([after.text, after.interrupted, after.process], ["存下的", true, null]);
});

test("待处理：正在问的那个问题不列两遍；停了的能接着，做完的不出", () => {
  const issues = [{ id: "i1", text: "他会飞", weak: false, step_id: "s1", quote: "", suggestion: "" }, { id: "i2", text: "可以更险", weak: true, step_id: null, quote: "", suggestion: "" }];
  const question = { id: "q", about: "issue", title: "第 1 步有个问题", body: "他会飞", options: [] };
  const waiting = { id: "j", kind: "push", state: "waiting", label: "推演", detail: { question } };
  const asked = toInbox(parts({ route: { issues } }), waiting);
  assert.deepEqual(asked.map((x) => [x.id, x.kind]), [["q", "issue"], ["i2", "tip"]]);
  assert.deepEqual(asked[1].options.map((o) => o.key), ["line", "ignore"]); // 没说是哪一步的，重推不了
  const kinds = (job, unfinished) => toInbox(parts({ push: { run: { unfinished } } }), { error: "", label: "推演", ...job }).map((x) => x.type);
  assert.deepEqual(kinds({ kind: "push", state: "stopped" }, true), ["confirm"]);
  assert.deepEqual(kinds({ kind: "push", state: "done" }, false), []);
  assert.deepEqual(kinds({ kind: "write", state: "stopped" }, false), []); // 底条有「继续生成」
  assert.deepEqual(kinds({ kind: "write", state: "failed" }, false), ["error"]);
});

test("侧栏的树：卷的进度从卡来；在跑、等作者的活标在卡上", () => {
  const card = (id, progress, chapters) => ({ kind: "card", id, title: id, preview: "", progress, waiting: 1, chapters, partial_chapters: 0, planned_chapters: 2 });
  const tree = toTree([{ kind: "volume", id: "v", name: "卷", cards: [card("a", "done", 3), card("b", "not_started", 0)] }, card("c", "working", 1)]);
  assert.deepEqual([tree[0].state, tree[0].chapters, tree[1].state], ["half", 3, "half"]);
  const jobs = { a: { state: "running" }, c: { state: "waiting" } };
  const [volume, last] = withJobs(tree, (id) => jobs[id]);
  assert.deepEqual([volume.children[0].running, volume.children[0].waiting, last.waiting], [true, 1, 2]);
});

test("总览：下一步的去处换成引用；没完的线按最近出现排", () => {
  const now = (target) => ({ title: "", words: 0, world: {}, usage: { today: 1, total: 2, by_task: { plot: 2 } }, next: { text: "", note: "", primary: { label: "", target } } });
  const to = (target) => toOverview(now(target), [], []).next.target;
  assert.deepEqual(["#/n/x/node/world", "#/n/x/card/new?volume=v", "#/n/x/card/c1", "#/n/x/volume/v1", "card:c2"].map(to), ["page:world", "new:card", "card:c1", "volume:v1", "card:c2"]);
  const line = (id, no, open = true) => ({ id, open, chapter_no: no, serial: 1 });
  const shown = toOverview(now("card:c"), [], [line("a", 2), line("b", 9), line("c", 20, false)]);
  assert.deepEqual([shown.lines.count, shown.lines.open, shown.lines.recent.map((l) => l.id)], [3, 2, ["b", "a"]]);
  assert.deepEqual(shown.usage.by_task, { push: 2 });
});

test("开书：有选项的出卡，没选项的给输入框，停了的能接着，后台在做时不出", () => {
  const cards = (more) => toOpeningCards({ started: true, card: null, asking: "", error: "", ...more });
  assert.deepEqual(cards({ state: "running" }), []);
  assert.equal(cards({ state: "asking", card: { id: "q1", options: [{}] } })[0].from, "answer");
  assert.deepEqual([cards({ state: "asking", asking: "谁说了算？" })[0].from, cards({ state: "asking", asking: "谁说了算？" })[0].options], ["said", []]);
  assert.equal(cards({ state: "stopped" })[0].from, "resume");
  assert.deepEqual(toOpeningCards({ started: false }), []);
});
