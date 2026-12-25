// 书架、总览、线库、正文四页主区的演示页：每种情况摆一个，数据全是写死的。只用来看效果和跑检查，不进正式软件。
// 组件要办的事落到写死的数据上，好让演示页能点；点了什么记在右下角那块黑底的小字里（__calls 里有全部的）。
import { createApp, reactive, ref } from "vue";
import LinesPage, { emptyView } from "../../frontend/js/linespage/LinesPage.js";
import OverviewPage from "../../frontend/js/overviewpage/OverviewPage.js";
import ReadPage from "../../frontend/js/readpage/ReadPage.js";
import ShelfNav from "../../frontend/js/shell/ShelfNav.js";
import ShelfPage from "../../frontend/js/shelfpage/ShelfPage.js";
import Sidebar from "../../frontend/js/shell/Sidebar.js";
import { hasDrafts } from "../../frontend/js/ui/drafts.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import * as data from "./fixtures.js";

const only = new URLSearchParams(location.search).get("case") || "";
const log = ref([]);
window.__calls = [];
window.__hasDrafts = hasDrafts;
const note = (name, payload) => {
  window.__calls.push({ name, payload: JSON.parse(JSON.stringify(payload ?? null)) });
  log.value = [...log.value, name + (payload === undefined ? "" : " " + JSON.stringify(payload))].slice(-6);
};
// 等一会儿才有结果；字里带「错」就失败
const later = (name, payload, result) =>
  new Promise((resolve, reject) =>
    setTimeout(() => {
      if (JSON.stringify(payload ?? "").includes("错")) return reject(new Error("保存失败：连不上本机服务。"));
      note(name, payload);
      resolve(result?.());
    }, 150),
  );

let made = 0;
function lineCase(name, title, more = {}) {
  const s = reactive({ kind: "lines", name, title, width: 1540, height: 1060, both: true, view: { ...emptyView(), ...more.view }, lines: data.lines(), pending: [...data.PENDING], seeds: data.seeds(), cards: data.CARDS, progress: data.PROGRESS, flashId: "", loading: false, error: "", ...more });
  s.view = { ...emptyView(), ...more.view };
  const line = (id) => s.lines.find((l) => l.id === id);
  const step = (id) => s.lines.flatMap((l) => l.steps).find((x) => x.id === id);
  const drop = (id) => s.lines.forEach((l) => (l.steps = l.steps.filter((x) => x.id !== id)));
  const at = (no) => ({ chapter_id: "ch" + no, no });
  const addLine = (a) => {
    const id = "new" + ++made;
    s.lines = [{ id, name: a.name, intro: a.intro, color: a.color || "#3F6B73", closed: false, people: [], steps: [] }, ...s.lines];
    if (a.spawn_from) step(a.spawn_from).relations.push({ kind: "spawn", line_id: id });
    return { id };
  };
  const seed = (id) => s.seeds.find((x) => x.id === id);
  const doing = {
    "line-create": addLine,
    "line-edit": (a) => Object.assign(line(a.id), { name: a.name, intro: a.intro }),
    "line-color": (a) => (line(a.id).color = a.color),
    "line-close": (a) => Object.assign(line(a.id), { closed: true, end_step_id: a.step_id }),
    "line-reopen": (a) => Object.assign(line(a.id), { closed: false, end_step_id: null }),
    "line-merge": (a) => {
      line(a.into_id).steps.push(...line(a.id).steps);
      s.lines = s.lines.filter((l) => l.id !== a.id);
    },
    "line-delete": (a) => (s.lines = s.lines.filter((l) => l.id !== a.id)),
    "line-pending": (a) => {
      const p = s.pending.find((x) => x.id === a.id);
      s.pending = s.pending.filter((x) => x.id !== a.id);
      return a.accept ? addLine(p) : undefined;
    },
    "step-line": (a) => {
      const moved = step(a.step_id);
      drop(a.step_id);
      if (a.line_id) line(a.line_id).steps.push(moved);
    },
    "relation-add": (a) => step(a.step_id).relations.push({ kind: a.kind, line_id: a.line_id }),
    "relation-remove": (a) => {
      const x = step(a.step_id);
      x.relations = x.relations.filter((r) => r.kind !== a.kind || r.line_id !== a.line_id);
    },
    "seed-create": (a) => void s.seeds.push({ id: "f-new" + ++made, text: a.text, planted: at(a.chapter_no), closed: null, planned_close: null, closed_text: "", line_id: a.line_id }),
    "seed-edit": (a) => Object.assign(seed(a.id), { text: a.text, planted: at(a.chapter_no), line_id: a.line_id }),
    "seed-close": (a) => Object.assign(seed(a.id), { closed_text: a.text, ...(a.chapter_no <= s.progress.last ? { closed: at(a.chapter_no), planned_close: null } : { planned_close: at(a.chapter_no) }) }),
    "seed-reopen": (a) => Object.assign(seed(a.id), { closed: null, planned_close: null, closed_text: "" }),
    "seed-delete": (a) => (s.seeds = s.seeds.filter((x) => x.id !== a.id)),
  };
  s.perform = (a) => later("perform", a, () => doing[a.type](a));
  return s;
}

function readCase(name, title, more = {}) {
  const s = reactive({ kind: "read", name, title, width: 1600, height: 1000, collapsed: true, bookName: "为美好的世界献上祝福！", toc: data.toc(), place: "ch1", size: 1, night: false, loading: false, error: "", people: data.PEOPLE, chapterFails: 0, slow: 0, text: data.TEXT, ...more });
  s.loadChapter = (id) =>
    new Promise((resolve, reject) =>
      setTimeout(() => {
        note("loadChapter", id);
        if (s.chapterFails-- > 0) return reject(new Error("读取失败：连不上本机服务。"));
        resolve(id === "ch1" || name !== "read" ? s.text : `${id} 的正文。\n\n${s.text}`);
      }, s.slow || 30),
    );
  s.loadPeople = () => later("loadPeople", undefined, () => s.people);
  s.record = (c) => later("record", c, () => ({ change_id: "x1" }));
  s.undo = (id) => later("undo", id);
  s.exportBook = () => later("export", s.exportAs);
  return s;
}

function shelfCase(name, title, more = {}) {
  const s = reactive({ kind: "shelf", name, title, width: 1600, height: 1000, collapsed: false, books: data.books(), prefs: { sort: "opened", view: "list" }, flashId: "", loading: false, error: "", ...more });
  s.rename = (id, text) => later("rename", { id, text }, () => void (s.books.find((b) => b.id === id).name = text));
  s.remove = (id) => later("remove", id, () => void (s.books = s.books.filter((b) => b.id !== id)));
  return s;
}

function overCase(name, title, more = {}) {
  const s = reactive({ kind: "overview", name, title, width: 1600, height: 1010, collapsed: false, overview: data.overview(), readChapter: 6, flashId: "", error: "", ...more });
  s.rename = (text) => later("rename", text, () => void (s.overview.title = text));
  s.create = (a) =>
    later("create", a, () => {
      const id = "n" + ++made;
      s.overview.tree.push({ type: a.kind, id, name: a.name, premise: a.premise, state: "none", chapters: 0, planned_chapters: 0, children: a.kind === "volume" ? [] : undefined });
      s.flashId = id;
    });
  return s;
}

const failed = "读取失败：连不上本机服务。已有的内容不受影响。";
const open = (lineId, stepId = "") => ({ view: { tab: "lines", lineId, stepId } });
const seedsTab = { view: { tab: "seeds", lineId: "", stepId: "" } };
const make = [
  () => lineCase("lines", "线库：故事线"),
  () => lineCase("line", "一条线自己的画面", open("army")),
  () => lineCase("line-step", "选中一步", (() => { const lines = data.lines(); return { lines, ...open("army", lines[0].steps[1].id) }; })()),
  () => lineCase("line-closed", "已完结的线", open("job")),
  () => lineCase("line-crossed", "别的线的步靠「交汇」画上来", (() => { const lines = data.lines(); return { lines, ...open("sword", lines[0].steps[3].id) }; })()),
  () => lineCase("line-empty", "没有步的线", { lines: [{ id: "e", name: "刚建的线", color: "#3F6B73", intro: "还没有步。", closed: false, people: [], steps: [] }], seeds: [], pending: [], ...open("e") }),
  () => lineCase("lines-none", "一条线都没有", { lines: [], pending: [], seeds: [] }),
  () => lineCase("lines-many", "线很多，名字介绍很长", { ...data.bigLibrary() }),
  () => lineCase("line-many", "几十步的线，字很长", { ...data.bigLibrary(), ...open("x0"), width: 1356 }),
  () => lineCase("line-low", "矮窗口里一条线的画面", { ...open("army"), height: 790 }),
  () => lineCase("lines-loading", "正在读取", { loading: true, height: 640 }),
  () => lineCase("lines-error", "读取失败", { error: failed, height: 640 }),
  () => lineCase("seeds", "线库：伏笔", seedsTab),
  () => lineCase("seeds-flash", "聊天里点「查看」过来的那条", { ...data.bigLibrary(), ...seedsTab, flashId: "g90" }),
  () => lineCase("seeds-none", "一条伏笔都没有", { seeds: [], ...seedsTab }),
  () => lineCase("seeds-many", "线和伏笔都很多", { ...data.bigLibrary(), ...seedsTab }),
  () => readCase("read", "正文：第 1 章"),
  () => readCase("read-night", "夜间", { night: true, collapsed: false }),
  () => readCase("read-gap", "没写的一段", { place: "gap:c1:0" }),
  () => readCase("read-holes", "中间有洞、只有卡里的章号", { toc: data.holedToc(), place: "ch5" }),
  () => readCase("read-last", "最后一页", { place: "gap:c4:0" }),
  () => readCase("read-many", "1200 章，名字很长，人很多", { toc: data.bigToc(), place: "ch3", people: data.MANY_PEOPLE, bookName: "名字特别特别特别特别特别特别特别特别特别特别特别特别特别特别长的书", collapsed: false }),
  () => readCase("read-none", "一章都没写", { toc: [data.toc()[4]], place: "" }),
  () => readCase("read-chapter-error", "这一章读取失败", { chapterFails: 1 }),
  () => readCase("read-chapter-loading", "这一章正在读取", { slow: 600000 }),
  () => readCase("read-loading", "目录正在读取", { toc: [], loading: true, height: 640 }),
  () => readCase("read-error", "目录读取失败", { toc: [], error: failed, height: 640 }),
  () => shelfCase("shelf", "书架：四本"),
  () => shelfCase("shelf-broken", "有打不开的书", { books: [...data.books(), ...data.BROKEN], height: 1160 }),
  () => shelfCase("shelf-many", "很多本", { books: data.manyBooks() }),
  () => shelfCase("shelf-grid", "很多本：卡片", { books: data.manyBooks(), prefs: { sort: "opened", view: "grid" } }),
  () => shelfCase("shelf-only-broken", "全都打不开", { books: data.BROKEN, height: 520 }),
  () => shelfCase("shelf-none", "一本都没有", { books: [], height: 520 }),
  () => shelfCase("shelf-loading", "正在读取", { books: [], loading: true, height: 640 }),
  () => shelfCase("shelf-error", "读取失败", { books: [], error: failed, height: 640 }),
  () => overCase("overview", "总览"),
  () => overCase("overview-1080p", "总览：1080p 屏的浏览器里（790 高）", { height: 790 }),
  () => overCase("overview-new", "新书", { overview: data.newOverview(), readChapter: 0 }),
  () => overCase("overview-many", "很多，名字很长", { overview: data.bigOverview() }),
  () => overCase("overview-many-1080p", "很多，名字很长，790 高", { overview: data.bigOverview(), height: 790 }),
  () => overCase("overview-loading", "正在读取", { overview: null, height: 640 }),
  () => overCase("overview-error", "读取失败", { overview: null, error: failed, height: 640 }),
];

const App = {
  components: { LinesPage, OverviewPage, ReadPage, ShelfNav, ShelfPage, Sidebar },
  setup() {
    const scenes = make.map((m) => m()).filter((s) => !only || s.name === only);
    window.__cases = Object.fromEntries(scenes.map((s) => [s.name, s]));
    const tree = data.overview().tree;
    return { scenes, tree, log, note };
  },
  template: `
  <div class="ui-root g-page">
    <h1>书架、总览、线库、正文演示页</h1>
    <div v-for="s in scenes.filter((x) => !x.away)" :key="s.name" class="g-case" :data-case="s.name"><h3>{{ s.title }}（{{ s.name }}）</h3>
      <div class="g-frame" :class="s.kind === 'lines' ? 'ui-on-card' : 'ui-on-paper'" :style="{ width: s.width + 'px', height: s.height + 'px' }">
        <div v-if="s.kind === 'lines'" class="g-lines" :class="{ 'g-lines--both': s.both }">
          <LinesPage v-model:view="s.view" book-name="为美好的世界献上祝福！" :lines="s.lines" :pending="s.pending" :seeds="s.seeds" :cards="s.cards" :progress="s.progress" :flash-id="s.flashId" :loading="s.loading" :error="s.error" closable :perform="s.perform"
                     @close="note('close')" @retry="note('retry')" @go="note('go', $event)" /></div>
        <template v-else-if="s.kind === 'read'">
          <Sidebar v-model:collapsed="s.collapsed" :class="{ 'ui-night': s.night }" :book="{ id: 'b1', name: s.bookName }" :tree="tree" page="read" default-model="deepseek-chat" />
          <ReadPage v-model:place="s.place" v-model:size="s.size" v-model:night="s.night" :book-name="s.bookName" :toc="s.toc" :loading="s.loading" :error="s.error" :load-chapter="s.loadChapter" :export-book="s.exportBook" :load-people="s.loadPeople" :record-change="s.record" :undo-change="s.undo"
                    @go="note('go', $event)" @retry="note('retry')" /></template>
        <template v-else-if="s.kind === 'shelf'">
          <ShelfNav v-model:collapsed="s.collapsed" :books="s.books.filter((b) => !b.broken)" default-model="deepseek-chat" />
          <ShelfPage v-model:prefs="s.prefs" :books="s.books" :flash-id="s.flashId" :loading="s.loading" :error="s.error" :rename="s.rename" :remove="s.remove"
                     @open="note('open', $event)" @new-book="note('new-book')" @open-folder="note('open-folder', $event)" @retry="note('retry')" /></template>
        <template v-else>
          <Sidebar v-model:collapsed="s.collapsed" :book="{ id: 'b1', name: s.overview?.title || '' }" :tree="s.overview?.tree || []" page="overview" default-model="deepseek-chat" />
          <OverviewPage :overview="s.overview" :read-chapter="s.readChapter" :flash-id="s.flashId" :error="s.error" :rename="s.rename" :create="s.create"
                        @inbox="note('inbox')" @go="note('go', $event)" @retry="note('retry')" /></template>
      </div>
    </div>
    <pre class="g-log" aria-hidden="true">{{ log.join('\\n') }}</pre>
  </div>`,
};

installUiScale();
const app = createApp(App);
app.config.errorHandler = (error) => {
  console.error(error);
  window.__galleryErrors = [...(window.__galleryErrors || []), String(error)];
};
app.config.warnHandler = (message) => {
  window.__galleryWarnings = [...(window.__galleryWarnings || []), message];
};
app.mount("#app");
window.__galleryReady = true;
