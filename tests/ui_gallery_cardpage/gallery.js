// 故事卡页中间内容区的演示页：每种情况摆一个，数据全是写死的。只用来看效果和跑检查，不进正式软件。
// 组件抛出来的动作落到写死的数据上，好让演示页能点；点了什么记在右下角那块黑底的小字里。
import { createApp, reactive, ref } from "vue";
import CardPage, { emptyView } from "../../frontend/js/cardpage/CardPage.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import { BRIEF, BROKEN_JOB, INBOX, LINES, LONG, MANY_LINES, SHORT_PREMISE, REVIEW_ITEMS, TEXT, WORLD, detailOf, mainCard, oldReviewsOf, reviewsOf, reworkOf, routeOf, seedsUpTo } from "./fixtures.js";

const query = new URLSearchParams(location.search);
const WIDE = Number(query.get("width")) || 1076; // 1600 宽窗口里、侧栏收起时中间内容区的宽
const NARROW = 860; // 侧栏展开时

const log = ref([]);
const note = (who, name, payload) => {
  log.value = [...log.value, who + " " + name + (payload === undefined ? "" : " " + JSON.stringify(payload))].slice(-6);
};

const written = (done, stages, more = {}) => {
  const route = routeOf({ done, stages, ...more });
  route.chapters.forEach((c) => (c.story = c.id === "c22" ? BRIEF : c.status === "planned" ? "" : `这一章讲「${c.title || "清掉两窝怪"}」。`));
  return { route, people: { world: structuredClone(WORLD), seeds: seedsUpTo(done), error: "" } };
};

function demo(name, title, data, view = {}, more = {}) {
  const s = reactive({
    name, title, width: WIDE, loading: false, error: "", card: mainCard(), cards: [{ id: "k1", name: "没有领地的英雄" }, { id: "k2", name: "故事二" }, { id: "k3", name: "蓝星的集市" }],
    lines: LINES.map((l) => ({ ...l, seeds: [] })), draft: null, writing: "", busy: false, doing: "", revising: [], places: [], broken: "", inbox: [], chapterDetail: null, reviews: { data: [], error: "", slot: null }, ...data, view: { ...emptyView(), ...view }, ...more,
  });
  const chapter = (id) => s.route.chapters.find((c) => c.id === id);
  const doing = {
    "edit-card": (a) => (s.card[a.field] = a.field === "scenes" ? a.value.map((text) => s.card.scenes.find((x) => x.text === text) || { text, used: false }) : a.value),
    "edit-stage": (a) => Object.assign(s.route.stages.find((g) => g.id === a.stageId), a.cells),
    "end-stage": (a) => (s.route.stages.find((g) => g.id === a.stageId).ended = true),
    "edit-chapter": (a) => (chapter(a.chapterId)[a.field] = a.value),
    "edit-text": (a) => {
      const paras = s.chapterDetail.text.split("\n\n");
      a.edits.forEach((e) => (paras[e.index] = e.value));
      s.chapterDetail.text = paras.filter(Boolean).join("\n\n");
    },
    opinion: (a) => {
      s.places = [{ chapter_id: a.chapterId, index: a.index, state: "doing" }];
      s.busy = true;
    },
    // 「修改」以后还是这一条，AI 改着；别的回答，这一条就收走了
    inbox: (a) => (s.inbox = a.answer.key === "revise" ? s.inbox.map((x) => (x.id === a.id ? { ...x, busy: "照你的话改这条意见" } : x)) : s.inbox.filter((x) => x.id !== a.id)),
    "set-tier": (a) => (s.people.world.people.find((p) => p.id === a.personId).tier = a.tier),
    "review-now": () => s.reviews.data.push({ ...s.reviews.data.at(-1), id: "v9", why: "asked", reason: "你说要审", state: "running", job_id: "j9", step: "checking", round: 0, fixes: [], opinions: [], ideas: [] }),
    "review-restore": (a) => (s.reviews.data.find((r) => r.id === a.id).ideas.find((x) => x.id === a.ideaId).state = "open"),
    "review-go-on": (a) => Object.assign(s.reviews.data.find((r) => r.id === a.id), { state: "running", job_id: "j8", step: "checking" }),
    "review-back": (a) => (s.reviews.data.find((r) => r.id === a.id).fixes.find((f) => f.chapter_id === a.where.chapter_id && f.index === a.where.index).state = "back"),
    stop: () => Object.assign(s, { writing: "", busy: false }),
  };
  // 等一会儿才有结果；带「错」字的、或者测试点名要失败的（__failNext = 原因）就失败
  s.perform = (a) =>
    new Promise((resolve, reject) =>
      setTimeout(() => {
        const reason = window.__failNext || (JSON.stringify(a).includes("错") ? "保存失败：连不上本机服务。" : "");
        window.__failNext = "";
        note(name, "perform", a);
        if (reason) return reject(new Error(reason));
        resolve(doing[a.type]?.(a));
      }, 120),
    );
  s.act = (a) => note(name, "act", a);
  s.todo = () => s.inbox.filter((x) => x.kind !== "tip").length;
  // 测试用：AI 照意见改好了
  s.revised = () => Object.assign(s, { places: [], busy: false, inbox: [...s.inbox, reworkOf(1, "林烬蹲在祭坛的台阶上啃饼，觉得这个人可以处。")] });
  return s;
}

const midway = (status = "partial") => written(26, 3, { extra: [{ status }] });
const reading = { chapterId: "c22" };
const App = {
  components: { CardPage },
  setup() {
    const only = query.get("case") || "";
    const long = (n) => LONG.slice(0, n);
    const crowd = () => {
      const data = written(84, 6);
      data.route.chapters.forEach((c, i) => (c.people = [...c.people, ...Array.from({ length: 2 }, (_, k) => ({ ref: `person:人物${(i * 2 + k) % 50}`, name: `很长名字的人物${(i * 2 + k) % 50}` }))]));
      data.people.world.people.push(...Array.from({ length: 50 }, (_, i) => ({ id: `人物${i}`, name: `很长名字的人物${i}`, tier: ["tool", "minor", "main"][i % 3], one: long(46) })));
      data.people.seeds.push(...Array.from({ length: 40 }, (_, i) => ({ id: `s${i}`, text: `${i} ${long(20 + i)}`, planted: { chapter_id: "c" + (i + 1), no: i + 1 }, closed: null, planned_close: null, closed_text: "" })));
      return data;
    };
    const longNames = () => {
      const data = written(26, 3);
      data.route.stages.forEach((g) => Object.assign(g, { name: long(30), goal: long(46) }));
      data.route.chapters.forEach((c) => (c.title = long(30)));
      return { ...data, card: mainCard({ name: long(40), bookName: long(44), prevId: "k0", nextId: "k2" }), inbox: Array.from({ length: 30 }, (_, i) => ({ ...INBOX[i % 4], id: INBOX[i % 4].id + i, title: long(46) })) };
    };
    const reviewed = (state = "done") => {
      const data = written(26, 3);
      return { ...data, inbox: REVIEW_ITEMS, reviews: { data: reviewsOf(data.route, state), error: "", slot: null } };
    };
    const scenes = [
      demo("empty", "刚建好，还是空的", { ...written(0, 0), card: mainCard({ name: "", premise: SHORT_PREMISE, scenes: [], canPromote: false }) }),
      demo("draft", "正在右边定第一张阶段卡", { ...written(0, 0), card: mainCard({ canPromote: false }), draft: { kind: "stage", name: "流民营地" }, inbox: [{ id: "idea:1", kind: "decision", type: "stage_card", title: "定第一张阶段卡", draft: {} }] }),
      demo("fresh", "定了第一张，一章没写", written(0, 1)),
      demo("main", "写了 26 章", { ...written(26, 3), inbox: INBOX }),
      demo("narrow", "侧栏展开时（内容区 860 宽）", { ...written(26, 3), inbox: INBOX }, {}, { width: NARROW }),
      demo("stage-done", "一个阶段写完，该定下一张", written(26, 2, { ended: true })),
      demo("planned", "定好了还没写", midway("planned")),
      demo("inbox", "审核页签", { ...written(26, 3), inbox: INBOX }, { tab: "inbox" }),
      demo("inbox-empty", "审核页签，空的", written(26, 3), { tab: "inbox" }),
      demo("review", "审核页签：审过几次，五类都有", reviewed(), { tab: "inbox" }),
      demo("review-running", "审核页签：正在审", reviewed("running"), { tab: "inbox" }),
      demo("review-stopped", "审核页签：停下了（860 宽）", reviewed("stopped"), { tab: "inbox" }, { width: NARROW }),
      demo("review-old", "审核页签：旧书，第一段是升级以前写的", { ...written(26, 3), reviews: { data: oldReviewsOf(written(26, 3).route), error: "", slot: null } }, { tab: "inbox" }),
      demo("review-held", "审核页签：正写着下一章（740 宽）", { ...reviewed(), doing: "写第 27 章", busy: true, inbox: REVIEW_ITEMS.map((x) => (x.id === "issue:9" ? { ...x, failed: "AI 试了两次没改出来，可以写一句想怎么改" } : x)) }, { tab: "inbox" }, { width: 740 }),
      demo("review-error", "审核页签：没读出来", { ...written(26, 3), reviews: { data: null, error: "读取失败：连不上本机服务。", slot: null } }, { tab: "inbox" }),
      demo("people", "人物与伏笔", { ...written(26, 3), inbox: INBOX }, { tab: "people" }),
      demo("people-narrow", "人物与伏笔（860 宽）", { ...written(26, 3), inbox: INBOX }, { tab: "people" }, { width: NARROW }),
      demo("people-empty", "人物与伏笔，空的", written(0, 1), { tab: "people" }),
      demo("people-error", "人物与伏笔，没读出来", { ...written(26, 3), people: { world: null, seeds: null, error: "读取失败：连不上本机服务。" } }, { tab: "people" }),
      demo("read", "看一章", { ...written(26, 3), inbox: INBOX, chapterDetail: detailOf("c22", "done") }, reading),
      demo("read-diff", "照意见改好一段，看过再定", { ...written(26, 3), inbox: [reworkOf(1, "林烬蹲在祭坛的台阶上啃饼，觉得这个人可以处。")], chapterDetail: detailOf("c22", "plain") }, reading),
      demo("read-loading", "看一章：正在读", written(26, 3), reading),
      demo("read-error", "看一章：没读出来", { ...written(26, 3), chapterDetail: { chapterId: "c22", error: "读取失败：连不上本机服务。已有的内容不受影响。" } }, reading),
      demo("thinking", "AI 正在想", { ...midway(), writing: "c27", busy: true, chapterDetail: detailOf("c27", "thinking") }, { chapterId: "c27" }),
      demo("writing", "正在写", { ...midway(), writing: "c27", busy: true, chapterDetail: detailOf("c27", "writing") }, { chapterId: "c27" }),
      demo("broken", "写到一半断了", { ...midway(), inbox: [BROKEN_JOB, ...INBOX], broken: "模型额度用完。", chapterDetail: detailOf("c27", "half") }, { chapterId: "c27" }),
      demo("unwritten", "看一章：还没写", { ...midway("planned"), chapterDetail: detailOf("c27", "none") }, { chapterId: "c27" }),
      demo("finished", "整张卡写完", { ...written(48, 3, { ended: true }), card: mainCard({ finished: true, nextId: "k2" }) }),
      demo("long", "六张阶段卡、84 章", { ...written(84, 6), inbox: INBOX }),
      demo("crowd", "几十个人物、几十个伏笔", crowd(), { tab: "people" }),
      demo("long-names", "名字都很长", longNames()),
      demo("long-names-inbox", "名字都很长：审核，30 件", longNames(), { tab: "inbox" }),
      demo("lines", "很多条故事线", { ...written(26, 3), route: MANY_LINES.route, lines: MANY_LINES.lines }),
      demo("loading", "整页：正在读", { ...written(0, 0), card: null }, {}, { short: true }),
      demo("error", "整页：没读出来", { ...written(0, 0), card: null }, {}, { error: "读取失败：连不上本机服务。", short: true }),
    ].filter((s) => !only || s.name === only);
    window.__scenes = Object.fromEntries(scenes.map((s) => [s.name, s]));
    return { scenes, log, note };
  },
  template: `
  <div class="ui-root ui-on-card g-page">
    <h1>故事卡页演示页</h1>
    <div v-for="s in scenes" :key="s.name" class="g-case" :data-case="s.name"><h3>{{ s.title }}（{{ s.name }}）</h3>
      <div class="g-frame" :class="{ 'g-frame--short': s.short }" :style="{ width: s.width + 'px' }">
        <CardPage v-model:view="s.view" :card="s.card" :cards="s.cards" :route="s.route" :lines="s.lines" :draft="s.draft" :writing="s.writing" :reviews="s.reviews" :busy="s.busy" :doing="s.doing" :revising="s.revising" :places="s.places" :broken="s.broken" :inbox="s.inbox" :todo-count="s.todo()"
                  :chapter-detail="s.chapterDetail" :people="s.people" :loading="s.loading" :error="s.error" closable :perform="s.perform"
                  @act="s.act" @go="note(s.name, 'go', $event)" @close="note(s.name, 'close')" @retry="note(s.name, 'retry')" />
      </div>
    </div>
    <pre class="g-log" aria-hidden="true">{{ log.join('\\n') }}</pre>
  </div>`,
};

if (!query.has("plain")) installUiScale();
const app = createApp(App);
app.config.errorHandler = (error) => {
  // 组件里抛的错要让检查脚本看得见
  console.error(error);
  window.__galleryErrors = [...(window.__galleryErrors || []), String(error)];
};
app.config.warnHandler = (message) => {
  window.__galleryWarnings = [...(window.__galleryWarnings || []), message];
};
app.mount("#app");
window.__galleryReady = true;
