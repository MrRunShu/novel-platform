// 故事卡页演示页用的写死的数据：故事和路线图演示页是同一本（../ui_gallery_stageroute/），这里补上正文、人物、待处理。不进正式软件。
import { CASES, routeOf } from "../ui_gallery_stageroute/fixtures.js";
import { LINES, PREMISE, SEEDS, SHORT_PREMISE } from "../ui_gallery_stageroute/story.js";

export { LINES, SHORT_PREMISE, routeOf };
export const MANY_LINES = CASES.lines;

const TIERS = { 林烬: "lead", 张老三: "minor", 苏清月: "tool", 米薇尔: "main", 莎莎: "minor", 薇薇安: "tool", 伊芙琳: "tool" };
const ONES = {
  林烬: "穿成流民的「英雄」。懒，嘴贫，靠攒强化点把自己养强。",
  张老三: "流民营地里的老流民，分过他半碗稀粥，替他挨过一刀。",
  苏清月: "流民营地的女领主。营地被灭后认定他就是那个英雄，一直在找他。",
  米薇尔: "精灵村的领主。守着小村子，想替父母争一口气。",
  莎莎: "精灵射手，被他从狗头人营地救回来。嘴上不饶人。",
  薇薇安: "联盟里的领主，借过矿给精灵村。",
  伊芙琳: "来投的修女，会治伤，知道四位神的事。",
};
export const WORLD = { people: Object.entries(TIERS).map(([name, tier]) => ({ id: name, name, tier, one: ONES[name] })) };
export const seedsUpTo = (done) =>
  SEEDS.filter((s) => s.planted <= done).map((s) => ({ id: s.id, text: s.what, planted: { chapter_id: "c" + s.planted, no: s.planted }, closed: s.closed && s.closed <= done ? { chapter_id: "c" + s.closed, no: s.closed } : null, planned_close: null, closed_text: "" }));

export const TEXT = [
  "修女是傍晚到的，背着一只比她人还宽的木箱。米薇尔在村口问了三句话，她答了三句，第四句是她自己说的：「我会治伤，不要工钱，管饭就行。」",
  "林烬蹲在祭坛的台阶上啃饼，听到「管饭就行」四个字，觉得这个人可以处。",
  "晚饭多摆了一副碗筷。莎莎盯着修女的木箱看了半天，问里面是不是装着刀。伊芙琳把箱子打开，是四只小小的木像，磨得发亮。",
  "「四位神。」她一只一只摆到桌上，「一位管打仗，一位管收成，一位管人心里想什么。」",
  "「第四位呢？」",
  "「第四位什么都不管。」伊芙琳把最后一只木像转了个方向，让它脸朝着门外，「祂只爱看热闹。」",
  "林烬手里的饼停在半空。他想起半夜亮起来的那块面板，想起看人打架那天多出来的点数，然后低头把饼吃完了。这事不能细想，细想饭就不香了。",
];
const HALF = [
  "考核还有九天。米薇尔把账本摊在桌上，粮差一截，人也差一截，她自己不说，眉头替她说了。",
  "林烬看了一眼账本，又看了一眼窗外。村子往北二里地有两窝怪，一窝狗头人，一窝他叫不出名字。清掉，粮路能近一半；清掉，他新得的那一招也总算有个地方试。",
  "「我出去转转。」他说。",
  "莎莎头也没抬：「转转带剑干什么。」",
  "「防身。」",
  "「你防的是怪的身吧。」",
  "他没接话，把那把石斧也别在了腰上。斧子是清上一窝怪的时候捡的，",
];
export const BRIEF = "修女伊芙琳傍晚找上门，说自己会治伤，不要工钱，管饭就行。村里多了一个能治伤的人。晚饭时她打开木箱，摆出四只木像，讲起四位神：前三位各管一样，第四位只爱看热闹。林烬听到这里停了一下，没有说破。这一章不打架，写添了一个人以后饭桌上的样子。";

const process = (more = {}) => ({ phase: null, skills: ["开头先给钩子"], thought: ["先写清点粮和人的正事，再让他借口出门；清怪放在后半章。"], found: ["「九天」和第 26 章对过，没有问题。", "有一句像套话。"], changed: [{ before: "空气仿佛凝固了", after: "谁也没说话" }], ...more });
export const detailOf = (id, kind) => ({
  done: { chapterId: id, text: TEXT.join("\n\n"), process: process() },
  plain: { chapterId: id, text: TEXT.join("\n\n"), process: null },
  half: { chapterId: id, text: HALF.join("\n\n"), process: process({ found: [], changed: [] }) },
  thinking: { chapterId: id, text: "", process: process({ phase: "thinking", thought: [], found: [], changed: [], skills: [] }) },
  writing: { chapterId: id, text: HALF.slice(0, 4).join("\n\n"), process: process({ phase: "writing", found: [], changed: [], skills: [] }) },
  checking: { chapterId: id, text: TEXT.join("\n\n"), process: process({ phase: "checking", changed: [], skills: [] }) },
  none: { chapterId: id, text: "", process: null },
}[kind]);

const point = (label, text, tone) => ({ label, text, ...(tone && { tone }) });
const SETTLE = [{ key: "fix", text: "解决", effect: "只改这一段，改好先给你看" }, { key: "line", text: "留作故事线", effect: "有意留着的谜才选它：放进线库，以后再揭开" }, { key: "ignore", text: "忽略", effect: "以后不再提" }];
export const INBOX = [
  { id: "issue:1", kind: "issue", type: "question", title: "第 15 章欠薇薇安一份人情，此后未再提及", points: [point("", "读者可能认为此事被遗忘。"), point("改法", "第 26 章补一句她来信催还", "changes")], link: "chapter:c15", options: SETTLE },
  { id: "ask:2", kind: "decision", type: "question", title: "四位神仅在第 22 章出现过，要不要当成一条故事线？", body: "当成故事线以后，定章时会提示引用。", link: "chapter:c22", options: [{ key: "a", text: "列为故事线", effect: "线库中新增「四位神」" }, { key: "b", text: "保留为伏笔", effect: "仅记录在「人物与伏笔」中" }] },
  { id: "pending:3", kind: "new", type: "batch", title: "4 样新内容，采纳吗？", yes: "采纳", groups: [
    { kind: "person", of: "", items: [{ id: "p1", name: "伊芙琳", text: "修女，会治伤", link: "person:伊芙琳" }, { id: "p2", name: "薇薇安", text: "联盟里的领主，借过矿", link: "person:薇薇安" }] },
    { kind: "setting", of: "", items: [{ id: "s1", name: "英雄祭坛", text: "觉醒职业的地方", link: "entry:s1" }] },
    { kind: "resource", of: "林烬", items: [{ id: "r1", name: "强化点", text: "升了系统以后剩 12 点", link: "person:林烬" }] }] },
  { id: "issue:4", kind: "tip", type: "question", title: "第 16–17 章节奏重复", points: [point("", "两章都在拉矿。")], link: "chapter:c16", options: [SETTLE[2]] },
];
export const BROKEN_JOB = { id: "job:9", kind: "error", type: "error", title: "写第 27 章", body: "模型额度用完。", yes: "从中断处继续", more: [{ key: "no", text: "不用了" }] };
export const reworkOf = (index, after, more = []) => ({ id: "rework:7", kind: "decision", type: "proposal", title: "照意见改好了 1 段", yes: "采用", link: "chapter:c22", edits: [{ id: "c22:" + index, chapter_id: "c22", no: 22, index, before: TEXT[index], after, why: "照说的压短了" }, ...more], stuck: [], opinions: [{ chapter_id: "c22", index, text: "压短一点" }] });
export const LONG = "一个特别长的名字用来看会不会把旁边的东西挤出去因为作者真的会这样起名字的而且还不止一次地这样起";

export const mainCard = (more = {}) => ({
  id: "k1", name: "没有领地的英雄", label: "故事一", bookName: "别人建城争霸，我把自己加成神", premise: PREMISE, prevId: "", nextId: "", canPromote: true, finished: false,
  scenes: [{ text: "全村一起吃一顿长桌饭", used: true }, { text: "他蹲着看别人打架", used: true }, { text: "藏着的本事当众露出来", used: false }],
  ...more,
});

// ---- 审核：审过两次，第二次五类都有；形状照 GET /cards/{卡}/reviews 和 /inbox ----

const place = (...nos) => nos.map((no) => ({ chapter_id: "c" + no, no, title: "" }));
const IGNORE = { key: "ignore", text: "忽略", effect: "以后不再提" };
const mapItem = (id, title, idea, more) => ({ id: "map:" + id, kind: "tip", type: "question", title, points: [point("", "两章都在拉矿。"), point("改法", "并在一起写。", "changes")], link: "chapter:c16", review: "v2", can_revise: true, idea: { what: "", kinds: [], choice: "", effect: "", merged: null, ...idea }, options: [{ key: "yes", text: idea.merged ? "换成这一章" : "采纳", effect: "图上改，正文不动" }, IGNORE], ...more });
export const REVIEW_ITEMS = [
  { id: "job:9", kind: "error", type: "error", title: "审核第 10～26 章", body: "模型额度用完。", yes: "从中断处继续", more: [{ key: "no", text: "不用了" }], review: "v2" },
  { ...reworkOf(1, "林烬蹲在祭坛的台阶上啃饼。"), review: "v2" },
  { ...INBOX[2], id: "pending:5", talk: true },
  { ...INBOX[0], id: "issue:9", review: "v2", can_revise: true, affects: place(19, 20) },
  mapItem("drop", "删掉第 17 章「拉矿」", { op: "drop", chapters: place(17) }, { affects: place(18, 19), warn: "删除后无法恢复\n会影响第 18、19 章" }),
  mapItem("merge", "第 16、17 章合成一章", { op: "merge", chapters: place(16, 17), merged: { title: "两窝怪", body: Array(12).fill("两窝怪一天清完，他拖着矿车回村。").join("\n\n") } }, { warn: "换上以后，原来的 2 章就没了，删除后无法恢复", revised: true }),
];
const fixOf = (no, state, more = {}) => ({ chapter_id: "c" + no, no, round: 3, index: 0, before: "那位女领主站在门口。", after: "苏清月站在门口。", why: "前面已经写过名字。", state, ...more });
// 旧书：第一段是升级以前写的
export const oldReviewsOf = (route) => [{ id: "v0", why: "old", stage_id: null, chapters: route.chapters.filter((c) => c.stage_id === route.stages[0].id).map((c) => ({ id: c.id, no: c.no, title: c.title })) }];
export function reviewsOf(route, state = "done") {
  const listed = (stage) => route.chapters.filter((c) => c.stage_id === stage.id).map((c) => ({ id: c.id, no: c.no, title: c.title }));
  const made = (id, stage, more) => ({ id, why: "stage", reason: "写完一个阶段", created: "", stage_id: stage.id, chapters: listed(stage), state: "done", job_id: null, step: "", round: 0, at: null, dropped: 0, error: "", fixes: [], opinions: [], ideas: [], ...more });
  const [first, second] = route.stages;
  const old = made("v1", first, { opinions: [{ id: "o1", text: "一处前后对不上", how: "照第 3 章的说法改", state: "solved" }], ideas: [{ id: "o2", text: "这一段太赶", how: "松一口气", state: "ignored" }], skipped: [{ chapter_id: "c4", no: 4, title: "" }], skills: ["收尾检查"] });
  const now = made("v2", second, { state, job_id: "j2", round: state === "running" ? 0 : 3, step: "checking", fixes: state === "running" ? [] : [fixOf(14, "now"), fixOf(21, "changed", { after: "" })], opinions: [{ id: "9", text: "", how: "", state: "open" }] });
  return [old, now];
}
