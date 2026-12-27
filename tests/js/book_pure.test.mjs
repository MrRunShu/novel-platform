// 取数层的纯函数：后端给的几份 → 页面要的样子。node --test 跑，由 tests/test_frontend_js.py 带起来。
import assert from "node:assert/strict";
import test from "node:test";
import { mergeRows, waitingCard } from "../../frontend/js/book/chatRows.js";
import { stepBody, toCardPage, toChapterDetail, toRun } from "../../frontend/js/book/cardShapes.js";
import { refGroups } from "../../frontend/js/book/refGroups.js";
import { countInbox, homeOf, inboxAt, toItem } from "../../frontend/js/book/inbox.js";
import { jobText, nodeName } from "../../frontend/js/labels/base.js";
import { toOverview, toTree, withWork } from "../../frontend/js/book/shapes.js";
import { COMMON } from "../../frontend/js/labels/base.js";

const step = (id, n, more = {}) => ({ id, n, stage_id: "z", event: "", choice: "绕路", options: [], done: true, result: "过去了", situation: "", situation_good: null, uses: [], new: [], relations: [], ...more });
const chapter = (id, no, status, stepIds = [], more = {}) => ({ id, no, title: "", story: "", status, step_ids: stepIds, out_of_date: false, ...more });
const parts = (more = {}) => ({
  card: { id: "c", title: "卡", core: "梗概" },
  route: { stages: [], steps: [], chapters: [], affected: {}, issues: [], added: [], drafts: { stages: [], steps: [], ...more.drafts }, ...more.route },
});
const around = { nodes: [{ id: "a" }, { id: "c" }, { id: "b" }], bookName: "书", job: null };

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
  // 定好的章都写完了，也只是下一章还没定；写完没写完由作者说
  const done = parts({ route: { steps, chapters: [chapters[0]] } });
  assert.equal(toCardPage(done, around).card.phase, "writing");
  assert.equal(toCardPage({ ...done, card: { ...done.card, finished: true } }, around).card.phase, "done");
});

test("正在写的那一章显示逐字来的；写完、看别的章，用库里的", () => {
  const material = { needs: [], withheld: [], techniques: [], materials: [], work: { thought: "", rounds: [] } };
  const job = { id: "j", kind: "write", state: "running", step: "writing", detail: { chapter_id: "c1", todo: [{}] } };
  const saved = { id: "c1", status: "partial", body: "存下的" };
  const live = { chapter_id: "c1", text: "存下的，又多了几个字" };
  assert.equal(toChapterDetail(saved, material, job, live).text, live.text);
  assert.equal(toChapterDetail(saved, material, job, live).process.phase, "writing");
  assert.equal(toChapterDetail({ ...saved, id: "c2" }, material, job, live).text, "存下的");
  const after = toChapterDetail(saved, material, { ...job, state: "stopped" }, undefined);
  assert.deepEqual([after.text, after.interrupted, after.process], ["存下的", true, null]);
});

test("写章过程：查出的、改掉的都列；作者手写的章没有", () => {
  const work = { thought: "先打架\n再逃跑", rounds: [{ problems: [{ quote: "他左手接刀", text: "左手断了" }], edits: [{ before: "左手", after: "右手", why: "" }] }] };
  const { process } = toChapterDetail({ id: "c1", status: "done", body: "" }, { needs: [], withheld: [], techniques: [], materials: [], work }, null, undefined);
  assert.deepEqual([process.phase, process.thought, process.found, process.changed], [null, ["先打架", "再逃跑"], ["「他左手接刀」左手断了"], [{ before: "左手", after: "右手" }]]);
});

test("加一张阶段卡：展开中、展开好、停了、没展开成", () => {
  const draftOf = (state, drafts) => toCardPage(parts({ drafts, route: { stages: [{ id: "home", premise: "他把箱子送进塔里", unconfirmed: [], touched: [] }] } }), { ...around, job: state && { id: "j", kind: "expand", state, step: "event", error: "没连上", detail: { premise: "新写的", stage_id: "" } } }).draft;
  assert.equal(draftOf(""), null);
  assert.deepEqual([draftOf("running").state, draftOf("running").premise], ["expanding", "新写的"]);
  assert.deepEqual([draftOf("stopped").state, draftOf("failed").state, draftOf("failed").error, draftOf("done")], ["idle", "failed", "没连上", null]);
  const ready = draftOf("done", { stages: [{ id: "d1", draft_of: "home", name: "送箱子", intro: "", est_chapters: 2 }], steps: [step("s9", 1, { stage_id: "d1" })] });
  assert.deepEqual([ready.state, ready.forStage, ready.premise, ready.stages[0].steps.length], ["draft", "home", "他把箱子送进塔里", 1]);
});

const item = (id, more = {}) => ({ id, kind: "decision", type: "question", title: id, card_id: "", ...more });
const asked = [
  item("world", { link: "page:world" }),
  item("plan", { card_id: "a" }),
  item("volume", { link: "volume:v" }),
  item("tip", { kind: "tip", card_id: "a" }),
  item("things", { kind: "new", type: "batch", groups: [{ kind: "line", items: [{}, {}] }, { kind: "person", items: [{}] }] }),
];

test("待处理：每一件都在一页上；批量的按样数，建议不催", () => {
  const ids = (place, cards) => inboxAt(asked, place, cards).map((x) => x.id);
  assert.deepEqual(ids({ kind: "card", id: "a" }), ["plan", "tip", "things"]);
  assert.deepEqual(ids({ kind: "volume", id: "v" }, ["a"]), ["plan", "volume", "tip", "things"]);
  assert.deepEqual(ids({ kind: "world" }), ["world", "things"]);
  assert.deepEqual(ids({ kind: "lines" }), ["things"]);
  assert.equal(countInbox(asked), 6);
  assert.deepEqual(asked.map(homeOf), ["page:world", "card:a", "volume:v", "card:a", "page:world"]);
});

test("侧栏的树：卷的进度从卡来；在跑的、待处理的标在各自上", () => {
  const card = (id, progress, chapters) => ({ kind: "card", id, title: id, preview: "", progress, chapters, partial_chapters: 0, planned_chapters: 2 });
  const tree = toTree([{ kind: "volume", id: "v", name: "卷", cards: [card("a", "done", 3), card("b", "not_started", 0)] }, card("c", "working", 1)]);
  assert.deepEqual([tree[0].state, tree[0].chapters, tree[1].state], ["half", 3, "half"]);
  const [volume, last] = withWork(tree, (id) => (id === "c" ? { state: "running" } : null), asked);
  assert.deepEqual([volume.waiting, volume.children[0].waiting, last.waiting, last.running], [1, 1, 0, true]);
});

test("总览：没有去处的下一步就是新建故事卡；当前那张卡标出来", () => {
  const now = (target) => ({ title: "", words: 0, world: {}, usage: { today: 1, total: 2, by_task: { plot: 2 } }, lines: { count: 1, open: 1, recent: [{ id: "l", serial: 1, color: "" }] }, next: { text: "", label: "", target } });
  const tree = [{ type: "card", id: "c", chapters: 1, children: [] }];
  const shown = toOverview(now("card:c"), tree, asked);
  assert.deepEqual([shown.next.target, shown.tree[0].is_current, shown.waiting, shown.usage.by_task], ["card:c", true, 6, { push: 2 }]);
  assert.match(shown.lines.recent[0].color, /^#/);
  assert.equal(toOverview(now(""), tree, []).next.target, "new:card");
});

test("聊天：重读记录时没变的行还是原来那个，新来的有了编号，后面接着长", () => {
  let n = 0;
  const newId = () => `r${++n}`;
  const said = { role: "user", uuid: "u1", text: "开推吧", quote: null };
  const reply = { role: "assistant", uuid: "a1", text: "好了。" };
  const first = mergeRows([], [said, reply], newId);
  assert.deepEqual(first.map((r) => [r.id, r.kind]), [["u1", "author"], ["a1", "ai"]]);
  const local = [first[0], { id: "x1", kind: "ai", text: "好了。" }]; // 刚逐字收完，还没有编号
  const again = mergeRows(local, [said, reply, { role: "event", event: "report", data: { title: "推完了", next: { text: "", label: "分章" } } }], newId);
  assert.equal(again[0], first[0]);
  assert.deepEqual([again[1].id, again[1].uuid, again[2].next.action], ["x1", "a1", "分章"]);
  assert.equal(mergeRows([], [{ role: "event", event: "以后新加的一种", data: {} }], newId).length, 0);
});

test("聊天：摆出来的确认卡，他说了别的、事情办完了就不再摆", () => {
  const card = { kind: "card", card: { id: "relay:c" } };
  assert.equal(waitingCard([{ kind: "author" }, card, { kind: "ai" }]).id, "relay:c");
  assert.equal(waitingCard([card, { kind: "author" }]), null);
  assert.equal(waitingCard([card, { kind: "report" }]), null);
});

test("没起名的卡、卷按排第几叫", () => {
  const card = (id, title) => ({ kind: "card", id, title, preview: "想躺平", progress: "not_started", chapters: 0, partial_chapters: 0, planned_chapters: 0 });
  const tree = toTree([card("a", "起过名"), { kind: "volume", id: "v", name: "", cards: [card("b", "")] }, card("c", "")]);
  assert.deepEqual([tree[0].label, tree[1].label, tree[1].children[0].label, tree[2].label], ["起过名", "第 1 卷", "故事二", "故事三"]);
  assert.deepEqual([nodeName(tree[0]), nodeName(tree[2])], ["起过名", "故事三 · 想躺平"]);
});

test("待处理的一件：说明拆成哪里不对、原文、改法；写清哪张卡第几步；停下来问的要先答", () => {
  const names = { nameOf: () => "送箱子", stepNo: () => 3 };
  const item = { id: "ask:1", kind: "issue", card_id: "c", link: "step:s3", title: "他哪来的船？", body: "没说过他有船\n原文：「上了船」\n让他借一条" };
  const shown = toItem(item, names);
  assert.deepEqual(shown.points.map((p) => [p.label, p.text]), [["", "没说过他有船"], ["原文", "「上了船」"], ["改法", "让他借一条"]]);
  assert.deepEqual([shown.from, shown.canWait], ["送箱子 · 第 3 步", false]);
  const later = toItem({ ...item, id: "issue:1", title: "第 3 步有个问题" }, names);
  assert.deepEqual([later.from, later.canWait], ["送箱子", true]); // 标题里写过第几步了
});

test("开书写清第几件、一共几件；推完收尾时不写成第几步", () => {
  const opening = (step) => jobText(toRun({ id: "j", kind: "opening", state: "running", step, detail: {} }));
  assert.equal(opening("想不一样的地方"), "开书第 2 件，共 6 件：想哪里和别人不一样");
  assert.equal(opening("想几个选项"), "正在定世界观和主角");
  const push = (step) => jobText(toRun({ id: "j", kind: "push", state: "running", step, detail: { n: 5 } }));
  assert.deepEqual([push("result"), push("writing")], ["第 5 步 · 正在构思结果", "推演收尾 · 正在写这张卡的回顾"]);
});

test("没起名的故事按先后叫：故事一、故事十、故事二十三", () => {
  assert.deepEqual([1, 10, 12, 20, 23, 100].map(COMMON.nthCard), ["故事一", "故事十", "故事十二", "故事二十", "故事二十三", "故事 100"]);
});

test("AI 起草的三种卡：标题、标签写成页面的叫法；第二张起的阶段卡带着上一段", () => {
  const names = { nameOf: () => "送箱子", stepNo: () => 0, lastStage: { name: "营地", before: "一无所有" } };
  const shown = (type, draft, title = "后端写的") => toItem({ id: "idea:1", kind: "decision", type, card_id: "c", link: "card:c", title, draft }, names);
  assert.equal(shown("stage_card", { kind: "stage", no: 1, stage: null }).title, "定第一张阶段卡");
  const second = shown("stage_card", { kind: "stage", no: 2, stage: null });
  assert.deepEqual([second.title, second.last.name, second.canWait, !!second.ai], ["定下一张阶段卡", "营地", false, false]);
  assert.equal(shown("stage_card", { kind: "stage", no: 1, stage: { id: "z" } }).title, "后端写的"); // 给已定的阶段加转折点
  const ideas = shown("chapter_ideas", { kind: "chapter", no: 5 });
  assert.deepEqual([ideas.title, ideas.ai], ["第 5 章写什么？", true]);
  assert.equal(shown("turning_point", { kind: "turn", no: 5 }).title, "第 5 章：出了什么事，怎么选？");
});

test("引用内容：没收的伏笔、人物（不含主角）、势力、写过的事；别的卡列写完的章；没读齐是空", () => {
  const lines = { seeds: [{ id: "f1", text: "名册上了锁", planted: { no: 2 }, closed: null }, { id: "f2", text: "收过的", planted: { no: 1 }, closed: { no: 3 } }] };
  const world = {
    kinds: [{ id: "k", builtin: "factions" }],
    people: [{ id: "p1", name: "阿吉", tier: "lead" }, { id: "p2", name: "老周", tier: "minor" }, { id: "p3", name: "还没点头的", tier: "tool", pending: true }],
    entries: [{ id: "e1", kind_id: "k", name: "夜班组" }, { id: "e2", kind_id: "x", name: "公司大厅" }],
  };
  const toc = [{ type: "volume", cards: [{ chapters: [{ id: "c0", no: 1, title: "到岗" }] }] }, { type: "card", chapters: [{ id: "c1", no: 2, title: "入席" }] }];
  const route = { chapters: [chapter("c1", 2, "done", ["s1"]), chapter("c2", 3, "planned", ["s2"])], steps: [step("s1", 1, { event: "电梯停了" }), step("s2", 2, { event: "还没写" })] };
  const groups = refGroups({ lines, world, toc, route });
  assert.deepEqual(groups.map((g) => g.items.map((x) => [x.ref, x.note])), [[["seed:f1", "第 2 章"]], [["person:p2", "次要人物"]], [["entry:e1", ""]], [["chapter:c0", "第 1 章"], ["step:s1", "第 2 章"]]]);
  assert.equal(refGroups({ lines, world, toc: null, route }), null);
});
