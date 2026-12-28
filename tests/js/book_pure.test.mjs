// 取数层的纯函数：后端给的几份 → 页面要的样子。node --test 跑，由 tests/test_frontend_js.py 带起来。
import assert from "node:assert/strict";
import test from "node:test";
import { mergeRows, skillsUsed, toRow, waitingCard } from "../../frontend/js/book/chatRows.js";
import { toCardPage, toChapterDetail, toRun, toVolume } from "../../frontend/js/book/cardShapes.js";
import { refGroups } from "../../frontend/js/book/refGroups.js";
import { countInbox, homeOf, inboxAt, toItem } from "../../frontend/js/book/inbox.js";
import { jobText, nodeName } from "../../frontend/js/labels/base.js";
import { freshOf, sentOf, toEdits } from "../../frontend/js/book/edits.js";
import { nextDots } from "../../frontend/js/ui/dotRow.js";
import { toOverview, toTree, withWork } from "../../frontend/js/book/shapes.js";
import { nextBox } from "../../frontend/js/app/nextBox.js";
import { COMMON } from "../../frontend/js/labels/base.js";

const step = (id, n, more = {}) => ({ id, n, stage_id: "z", event: "", choice: "绕路", options: [], done: true, result: "过去了", situation: "", situation_good: null, uses: [], new: [], relations: [], ...more });
const chapter = (id, no, status, stepIds = [], more = {}) => ({ id, no, title: "", story: "", status, step_ids: stepIds, out_of_date: false, ...more });
const parts = (more = {}) => ({
  card: { id: "c", title: "卡", core: "梗概" },
  route: { stages: [], steps: [], chapters: [], affected: {}, issues: [], added: [], drafts: { stages: [], steps: [], ...more.drafts }, ...more.route },
});
const around = { nodes: [{ id: "a", planned_chapters: 3 }, { id: "c", label: "故事二", planned_chapters: 0 }, { id: "b", planned_chapters: 1 }], bookName: "书", job: null };

const volumeSteps = (steps, chapters = []) => toVolume({ id: "v", lines: [], cards: [{ id: "c", chapter_list: chapters, steps }] }, (x) => x, () => "名").cards[0].steps;
test("卷纲页的一步：没推出来的结果是空；没分章的写没写是 null，它的几章都写完才算写了", () => {
  const steps = [step("s1", 1), step("s2", 2, { done: null }), step("s3", 3, { situation: "下雨了", situation_good: false })];
  assert.deepEqual(volumeSteps(steps).map((s) => s.result), [{ ok: true, text: "过去了", tone: null, extra: "" }, null, { ok: true, text: "过去了", tone: "bad", extra: "下雨了" }]);
  assert.deepEqual(volumeSteps(steps).map((s) => s.written), [null, null, null]);
  assert.deepEqual(volumeSteps(steps, [chapter("c1", 1, "done", ["s1", "s2"]), chapter("c2", 2, "partial", ["s2"])]).map((s) => s.written), [true, false, false]);
});

test("故事卡页：前后是哪张、头一章在全书是第几章；想看的场景写过没有；AI 正干着活不能升级为卷", () => {
  const given = parts({ route: { steps: [step("s1", 1)] } });
  given.card.scenes = [{ text: "骂人", used_in: "c1" }, { text: "吃饭", used_in: null }];
  const { card } = toCardPage(given, around);
  assert.deepEqual([card.prevId, card.nextId, card.firstNo, card.canPromote], ["a", "b", 4, true]);
  assert.deepEqual(card.scenes, [{ text: "骂人", used: true }, { text: "吃饭", used: false }]);
  assert.equal(toCardPage(given, { ...around, job: { kind: "outline", state: "running", detail: {} } }).card.canPromote, false);
});

test("故事卡页：正在写哪一章、正在改哪几段、上一次怎么断的", () => {
  const page = (job, inbox) => toCardPage(parts(), { ...around, job, inbox });
  assert.deepEqual([page(null).writing, page(null).busy, page(null).revising], ["", false, []]);
  assert.equal(page({ kind: "write", state: "running", detail: { chapter_id: "c3" } }).writing, "c3");
  assert.equal(page({ kind: "write", state: "running", detail: { chapter_id: null } }).writing, ""); // 在连读整个阶段
  assert.deepEqual(page({ kind: "rework", state: "running", detail: { notes: [{ index: 2 }] } }).revising, [{ index: 2 }]);
  assert.equal(page({ kind: "write", state: "failed", error: "额度用完", detail: {} }).broken, "额度用完");
  assert.equal(page({ kind: "outline", state: "done", detail: {} }, [{ id: "job:1", body: "没连上" }]).broken, "没连上"); // 后来又起草过：从待处理里认
});

test("右边摆着的草稿：图照它撑开；给已定的阶段加转折点不算", () => {
  const draft = (one) => toCardPage(parts(), { ...around, inbox: [{ id: "x" }, { id: "idea:1", draft: one }] }).draft;
  assert.deepEqual(draft({ kind: "stage", stage: null, body: { name: "营地" } }), { kind: "stage", name: "营地" });
  assert.deepEqual(draft({ kind: "chapter", stage: { id: "z" }, body: {} }), { kind: "chapter", name: "" });
  assert.equal(draft({ kind: "stage", stage: { id: "z" }, body: {} }), null);
  assert.equal(toCardPage(parts(), around).draft, null);
});

test("聊天栏顶上的框：正在干活能停；等他定的就在下面；该做什么照后端说的，知道写到哪就说清是第几张、是不是接着写", () => {
  const box = (more) => nextBox({ run: null, card: null, next: null, error: "", route: null, ...more });
  const shown = (more) => [box(more).state, box(more).text];
  const route = (stages, chapters = []) => ({ stages: Array(stages).fill({}), chapters });
  assert.deepEqual(shown({ run: { kind: "outline", act: "chapter" } }), ["running", "想这一章写什么"]);
  assert.deepEqual(shown({ run: { kind: "write", n: 27, phase: "writing" } }), ["running", "写第 27 章"]);
  assert.deepEqual(shown({ next: { kind: "stage", label: "定阶段卡", text: "定「卡」的阶段卡" }, route: route(0) }), ["todo", "定第一张阶段卡"]);
  assert.deepEqual(shown({ next: { kind: "stage", label: "定阶段卡", text: "" }, route: route(1) }), ["todo", "定下一张阶段卡"]);
  const write = { kind: "write", label: "写第 5 章", text: "写「卡」的第 5 章" };
  assert.deepEqual(shown({ next: write, route: route(1) }), ["todo", "写第 5 章"]);
  assert.deepEqual(shown({ next: write, route: route(1, [{ status: "partial", no: 5 }]) }), ["todo", "接着写第 5 章"]);
  assert.deepEqual(shown({ next: write }), ["todo", "写「卡」的第 5 章"]); // 在别的页：写明是哪张卡
  assert.deepEqual(shown({ next: { kind: "first_card", label: "新故事卡", text: "写第一张故事卡" } }), ["todo", "写第一张故事卡"]);
  const answer = { kind: "answer", label: "去定", text: "「卡」的转折点怎么选等你定" };
  assert.deepEqual(shown({ next: answer, card: { draft: { kind: "turn", no: 5 } } }), ["here", "第 5 章的转折点怎么选"]);
  assert.deepEqual(shown({ next: answer, card: { draft: { kind: "stage", no: 2, stage: null } } }), ["here", "下一张阶段卡"]);
  assert.deepEqual(shown({ next: answer, card: { title: "给「营地」加一个转折点", draft: { kind: "stage", no: 1, stage: { id: "z" } } } }), ["here", "给「营地」加一个转折点"]);
  assert.deepEqual(shown({ next: answer }), ["todo", answer.text]); // 那一件在别的页上
  assert.equal(box({ card: { type: "story" } }).state, "here");
  // 有东西等着采用、点头：先定它；建议不催，出错的下一步本来就是接着写
  const waits = (card) => shown({ next: write, route: route(1), card });
  assert.deepEqual(waits({ type: "proposal", title: "照意见改好了 1 段" }), ["here", "照意见改好了 1 段"]);
  assert.deepEqual(waits({ type: "question", title: "建议", canWait: true }), ["todo", "写第 5 章"]);
  assert.deepEqual(waits({ type: "error", title: "写第 5 章" }), ["todo", "写第 5 章"]);
  assert.deepEqual(shown({ next: { kind: "world", label: "定世界观", text: "先定下世界观和主角" }, card: { type: "template", title: "想写什么样的世界？" } }), ["here", "想写什么样的世界？"]);
  // 在别的页，AI 正在那张卡上写：能过去看
  const busy = box({ next: { kind: "busy", label: "", text: "正在写第 1 章", target: "card:c" } });
  assert.deepEqual([busy.state, busy.small, busy.text, busy.button], ["see", "正在", "写第 1 章", "去看"]);
  assert.deepEqual([box({}).state, box({ error: "没连上" }).tip, box({ next: { kind: "busy", label: "", text: "正在起草" } }).state], ["idle", "没连上", "idle"]);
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
  assert.deepEqual([after.text, after.process], ["存下的", null]);
});

test("写章过程：查出的、改掉的都列；作者手写的章没有", () => {
  const work = { thought: "先打架\n再逃跑", rounds: [{ problems: [{ quote: "他左手接刀", text: "左手断了" }], edits: [{ before: "左手", after: "右手", why: "" }] }] };
  const { process } = toChapterDetail({ id: "c1", status: "done", body: "" }, { needs: [], withheld: [], techniques: ["钩子"], materials: [], work }, null, undefined);
  assert.deepEqual([process.phase, process.skills, process.thought, process.found, process.changed], [null, ["钩子"], ["先打架", "再逃跑"], ["「他左手接刀」左手断了"], [{ before: "左手", after: "右手" }]]);
});

const item = (id, more = {}) => ({ id, kind: "decision", type: "question", title: id, card_id: "", ...more });
const asked = [
  item("world", { link: "page:world" }),
  item("plan", { card_id: "a" }),
  item("volume", { link: "volume:v" }),
  item("tip", { kind: "tip", card_id: "a" }),
  item("things", { kind: "new", type: "batch", groups: [{ kind: "line", items: [{}, {}] }, { kind: "person", items: [{}] }] }),
];

test("待处理：每一件都在一页上；一批新内容算一件，建议不催", () => {
  const ids = (place, cards) => inboxAt(asked, place, cards).map((x) => x.id);
  assert.deepEqual(ids({ kind: "card", id: "a" }), ["plan", "tip", "things"]);
  assert.deepEqual(ids({ kind: "volume", id: "v" }, ["a"]), ["plan", "volume", "tip", "things"]);
  assert.deepEqual(ids({ kind: "world" }), ["world", "things"]);
  assert.deepEqual(ids({ kind: "lines" }), ["things"]);
  assert.equal(countInbox(asked), 4);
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
  assert.deepEqual([shown.next.target, shown.tree[0].is_current, shown.waiting, shown.usage.by_task], ["card:c", true, 4, { push: 2 }]);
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
  const titled = toItem({ id: "issue:2", kind: "issue", card_id: "", title: "第 16 章：主角没有变化", body: "原文：「他走了」\n让他学会收刀", titled: true }, names);
  assert.deepEqual(titled.points.map((p) => [p.label, p.text]), [["原文", "「他走了」"], ["改法", "让他学会收刀"]]); // 哪里不对写在标题里了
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

test("审核断了、改一条意见没改成：照样摆出来，可是不挡着往下写；原因也写在那一条上", () => {
  const known = { nameOf: () => "故事一", stepNo: () => 0, sideJob: { id: "j", state: "failed", error: "额度用完", detail: { item: "issue:1" } } };
  const item = (id, more) => toItem({ id, kind: "error", type: "error", title: "t", card_id: "k", ...more }, known);
  assert.deepEqual([item("job:x", { review: "r" }), item("job:j"), item("job:写章")].map((x) => [x.aside, x.canWait]), [[true, true], [true, true], [false, false]]);
  const opinion = item("issue:1", { kind: "issue", type: "question", body: "没变化\n让他学会\n会对不上的：第 3 章" });
  assert.equal(opinion.failure, "没做成：额度用完");
  assert.deepEqual(opinion.points.map((p) => p.label), ["", "改法", "会对不上"]);
});

test("聊天：审完的结果卡自成一种，不冒充写章的交代，也不把等他确认的卡挤掉", () => {
  const event = (name, data) => toRow({ role: "event", event: name, data });
  const review = { id: "r", fixed: 1, waiting: 2, tips: 0 };
  const done = event("report", { title: "第 3～6 章审完了", body: "改好了", link: "inbox:k", review });
  assert.deepEqual(done, { kind: "review", title: "第 3～6 章审完了", body: "改好了", link: "inbox:k", review });
  assert.equal(event("report", { title: "写好了" }).kind, "report");
  assert.deepEqual(waitingCard([{ kind: "card", card: { id: "c" } }, done]), { id: "c" });
});

// ---- 左边改过的几处 ----

const place = (id, more = {}) => ({ id, kind: "add", text: `第 ${id} 处`, before: "", where: "", ref: "", read: false, direct: false, changes: [`c${id}`], ...more });
const editsData = (items, more = {}) => ({ items, total: items.length, unread: items.filter((x) => !x.read && !x.direct).length, last_batch: [], ...more });

test("改动：分没读、读过、直接改好；发出去以后才改的不算在读", () => {
  const data = editsData([place("d"), place("c", { direct: true, read: true }), place("b"), place("a", { read: true })], { last_batch: ["a"] });
  const now = toEdits({ data, error: "" });
  assert.deepEqual([now.unread, now.total, now.reading, now.items.map((x) => x.state).join()], [2, 4, false, "unread,direct,unread,read"]);
  assert.deepEqual(now.last.map((x) => x.id), ["a"]);
  assert.equal(toEdits({ data }, sentOf(data)).reading, true);
  const more = editsData([place("e"), ...data.items]);
  const later = toEdits({ data: more }, sentOf(data));
  assert.deepEqual([later.reading, later.items.filter((x) => x.sending).map((x) => x.id)], [false, ["d", "b"]]);
  assert.equal(sentOf(editsData(Array.from({ length: 85 }, (_, i) => place(`m${i}`)))).size, 30); // 一句话最多带这么多
  assert.deepEqual([toEdits({ data: null, error: "没连上" }).ready, toEdits({ data: null, error: "没连上" }).error], [false, "没连上"]);
});

test("改动：只有新来的、又改了一次的算刚改的；撤掉以后露出来的旧的不算", () => {
  const ids = (was, now) => freshOf(was, now).map((x) => x.id);
  const [a, b, c] = ["a", "b", "c"].map((id) => place(id));
  assert.deepEqual(ids([b, a], [c, b, a]), ["c"]);
  assert.deepEqual(ids([b, a], [a]), []);
  assert.deepEqual(ids([b, a], [{ ...b, changes: ["cb", "x"] }, a]), ["b"]);
  assert.deepEqual(ids([{ ...b, changes: ["cb", "x"] }, a], [b, a]), []);
  assert.deepEqual(ids([], [b, a]), ["b", "a"]);
  assert.deepEqual(ids([c, b], [b, a]), []); // 清单最多列两百处：撤掉一处，后面补上一处旧的
});

test("改动的点：新的落下来，删的掏空，撤掉的抬起，挤出去的不算撤掉；读过的只变浅；不要动画时直接换", () => {
  const dots = (was, items, more = {}) => nextDots(was, toEdits({ data: editsData(items) }).items, { most: 2, ...more });
  const first = dots([], [place("b"), place("a")]);
  assert.deepEqual(first.map((d) => [d.id, d.fx]), [["a", ""], ["b", ""]]);
  const added = dots(first, [place("c", { kind: "del" }), place("b"), place("a")], { news: ["c"] });
  assert.deepEqual(added.map((d) => [d.id, d.fx, d.leaving]), [["b", "", false], ["c", "hollow", false]]);
  const undone = dots(added, [place("b"), place("a")], { news: ["c"] });
  assert.deepEqual(undone.map((d) => [d.id, d.fx, d.leaving]), [["a", "", false], ["b", "", false], ["c", "lift", true]]);
  assert.deepEqual(dots(added, [place("b"), place("a")], { still: true }).map((d) => d.id), ["a", "b"]);
  const read = dots(first, [place("b", { read: true }), place("a", { read: true })]);
  assert.deepEqual(read.map((d) => [d.state, d.turn, d.fx]), [["read", 0, ""], ["read", 45, ""]]);
  assert.equal(dots(first, [place("b", { read: true }), place("a", { read: true })], { small: true })[1].fx, "glow");
});

test("AI 主动接话前的那一行：不是他说的话；它后面用上的 Skill 算在这一次头上", () => {
  const row = toRow({ role: "notice", uuid: "u", why: "requirements", count: 2, text: "你加了 2 条要求", review_id: "" });
  assert.deepEqual([row.kind, row.text, row.can], ["notice", "你加了 2 条要求", ["rewind", "fork"]]);
  const rows = [{ id: "1", kind: "author", skills: [{ name: "钩子" }] }, { id: "2", kind: "ai" }, { id: "3", ...row }, { id: "4", kind: "ai" }];
  assert.deepEqual([...skillsUsed(rows, false)], [["2", ["钩子"]]]);
  assert.equal(waitingCard([{ kind: "card", card: { id: "k" } }, row]).id, "k"); // 摆着等他点头的还在
});
