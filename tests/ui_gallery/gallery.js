// 界面底座的演示页：把每个小件的每种状态摆出来，数据全是写死的。只用来看效果和跑检查，不进正式软件。
// 每一格的做法就是那个组件的用法例子；点了什么会记在右下角那块黑底的小字里。
import { createApp, reactive, ref } from "vue";
import ChatStatusBar from "../../frontend/js/chatbar/ChatStatusBar.js";
import { CREATE, REMOVE } from "../../frontend/js/labels/base.js";
import RouteMap from "../../frontend/js/route/RouteMap.js";
import SettingsDialog from "../../frontend/js/settings/SettingsDialog.js";
import ShelfNav from "../../frontend/js/shell/ShelfNav.js";
import Sidebar from "../../frontend/js/shell/Sidebar.js";
import BrokenBook from "../../frontend/js/ui/BrokenBook.js";
import Capsule from "../../frontend/js/ui/Capsule.js";
import CreateForm, { emptyDraft, isDirty } from "../../frontend/js/ui/CreateForm.js";
import ConfirmDialog from "../../frontend/js/ui/ConfirmDialog.js";
import Dialog from "../../frontend/js/ui/Dialog.js";
import EditInPlace from "../../frontend/js/ui/EditInPlace.js";
import FormActs from "../../frontend/js/ui/FormActs.js";
import FormPopover from "../../frontend/js/ui/FormPopover.js";
import LineChip from "../../frontend/js/ui/LineChip.js";
import LinePicker from "../../frontend/js/ui/LinePicker.js";
import Notice from "../../frontend/js/ui/Notice.js";
import PageHeader from "../../frontend/js/ui/PageHeader.js";
import Popover from "../../frontend/js/ui/Popover.js";
import ResultMark from "../../frontend/js/ui/ResultMark.js";
import SearchBox from "../../frontend/js/ui/SearchBox.js";
import Segmented from "../../frontend/js/ui/Segmented.js";
import SelectMenu from "../../frontend/js/ui/SelectMenu.js";
import StateBlock from "../../frontend/js/ui/StateBlock.js";
import TwoPane from "../../frontend/js/ui/TwoPane.js";
import { hasDrafts, openDraftsOf, useDraft } from "../../frontend/js/ui/drafts.js";
import { LINE_COLORS, nextLineColor } from "../../frontend/js/ui/linePalette.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import { BOOKS, LINES, LONG_TREE, MANY_LINES, SETTINGS_CASES, SETTINGS_FOLLOWING, SETTINGS_NO_CONTEXT, SKILL_SHELF, STORAGE_CASES, TREE, makeRoute, showcaseRoute, thinkingRoute, volumeRoute } from "./fixtures.js";

const SWATCHES = ["bg", "surface", "paper", "ink", "ink-2", "muted", "faint", "deep", "mid-green", "soft", "soft-2", "ring", "line", "dashed", "ai-bg", "ai-tag", "honey", "delete", "ok", "bad", "err-bg", "warn-ink"];

// 一张会动的路线图：把组件抛出来的事件落到写死的数据上，好让演示页能点、能拖
function routeDemo(name, source, extra = {}) {
  const state = reactive({ name, mode: "open", routeId: name, selected: "", steps: source.steps, zones: source.zones, lines: [...(extra.lines || LINES)], redo: null, ...extra });
  const step = (id) => state.steps.find((s) => s.id === id);
  state.on = {
    "assign-line": ({ stepIds, lineId }) => stepIds.forEach((id) => (step(id).lineId = lineId || "")),
    "create-line": ({ stepIds, name: lineName, intro }) => {
      const line = { id: "new" + state.lines.length, name: lineName, intro, color: nextLineColor(state.lines.map((l) => l.color)), seeds: [] };
      state.lines.push(line);
      stepIds.forEach((id) => (step(id).lineId = line.id));
    },
    "edit-step": ({ stepId, field, value }) => (step(stepId)[field] = value),
    "pick-option": ({ stepId, index }) => {
      const s = step(stepId);
      Object.assign(s, { pending: false, choice: s.options[index], options: s.options.filter((_, k) => k !== index), result: { ok: true, text: "选好了", tone: null, extra: "" } });
    },
    "move-divider": ({ stageId, beforeStepId }) => {
      const at = state.steps.findIndex((s) => s.id === beforeStepId);
      const old = state.steps.findIndex((s) => s.stageId === stageId);
      const left = state.steps[old - 1].stageId;
      state.steps.forEach((s, i) => {
        if (i >= Math.min(at, old) && i < Math.max(at, old)) s.stageId = at < old ? stageId : left;
      });
    },
    "merge-stage": ({ stageId }) => {
      const first = state.steps.findIndex((s) => s.stageId === stageId);
      const left = state.steps[first - 1].stageId;
      state.steps.forEach((s) => s.stageId === stageId && (s.stageId = left));
      state.zones = state.zones.filter((z) => z.id !== stageId);
    },
    "group-stage": ({ stepIds }) => {
      const zone = { id: "g" + state.zones.length, no: "＊", name: "新的一张", premise: "" };
      const at = state.zones.findIndex((z) => z.id === step(stepIds[0]).stageId);
      state.zones.splice(at + 1, 0, zone);
      stepIds.forEach((id) => (step(id).stageId = zone.id));
    },
    // AI 又推出一步
    grow: () => {
      const n = state.steps.length + 1;
      state.steps.push({ id: "n" + n, stageId: state.steps[n - 2].stageId, event: "新推出来的变故 " + n, choice: "接着走", options: ["换条路"], result: { ok: true, text: "走通了", tone: null, extra: "" }, lineId: "", written: null, unconfirmed: true });
    },
    // 换了一张卡：同一个组件，整份数据换掉
    swap: () => {
      const other = makeRoute(9, { perZone: 3 });
      other.steps.forEach((s) => (s.id = "w" + s.id));
      Object.assign(state, { routeId: state.routeId + "'", steps: other.steps, zones: other.zones, selected: "" });
    },
    // 调整走向：从第 2 步改走第一条没选的选项，接回第 5 步
    redo: () => {
      state.selected = "";
      state.redo = state.redo ? null : { fromStepId: state.steps[1].id, toStepId: state.steps[4].id, candidates: [state.steps[3].id, state.steps[4].id, state.steps[5].id], optionIndex: 0 };
    },
    rejoin: ({ stepId }) => (state.redo = { ...state.redo, toStepId: stepId }),
    "split-stage": ({ stepId }) => {
      const at = state.steps.findIndex((s) => s.id === stepId);
      const old = state.steps[at].stageId;
      const zone = { id: "p" + state.zones.length, no: "＊", name: "另起的一张", premise: "" };
      state.zones.splice(state.zones.findIndex((z) => z.id === old) + 1, 0, zone);
      for (let i = at; i < state.steps.length && state.steps[i].stageId === old; i++) state.steps[i].stageId = zone.id;
    },
  };
  // window.__failRoute = "原因" 时下一次失败
  state.perform = async ({ type, ...more }) => {
    await new Promise((resolve) => setTimeout(resolve, 60));
    if (window.__failRoute) {
      const reason = window.__failRoute;
      window.__failRoute = "";
      throw new Error(reason);
    }
    state.on[type]?.(more);
    return true;
  };
  return state;
}

// 没存的字：same 为真时两张卡共用一格，用来看换了卡字会不会串
const DraftDemo = {
  props: { id: { type: String, required: true }, save: { type: Function, required: true } },
  setup(props) {
    const { draft, open, save, drop } = useDraft(() => `card:${props.id}/demo`, () => ({ text: "原来的字 " + props.id }));
    return { draft, open, drop, submit: () => save((now) => props.save(props.id, now.text)) };
  },
  template: `
    <button v-if="!draft" type="button" class="ui-lk" @click="open">改 {{ id }}</button>
    <form v-else @submit.prevent="submit"><input v-model="draft.now.text" class="ui-in" aria-label="草稿"><FormActs :busy="draft.busy" :error="draft.error" @cancel="drop" /></form>`,
  components: { FormActs },
};

const App = {
  components: {
    BrokenBook, Capsule, ChatStatusBar, ConfirmDialog, CreateForm, Dialog, DraftDemo, EditInPlace, FormPopover, LineChip, LinePicker, Notice, PageHeader, Popover, ResultMark, RouteMap, SearchBox, Segmented,
    SelectMenu, SettingsDialog, ShelfNav, Sidebar, StateBlock, TwoPane,
  },
  setup() {
    const log = ref([]);
    const note = (name, payload) => {
      log.value = [...log.value, name + (payload === undefined ? "" : " " + JSON.stringify(payload))].slice(-6);
    };
    const open = ref(new URLSearchParams(location.search).get("open") || ""); // 一打开就弹哪个框：settings-full-providers、delete、new-book…
    const seg = ref("b");
    const sel = ref("b");
    const pop = ref(false);
    const name = ref("欠债三亿的冒险者");
    const pane = ref("both");
    const side = reactive({ collapsed: false, min: true, draft: { volumeId: "v1", text: "和真被迫去讨伐冬将军" }, flashId: "k5", tree: TREE, current: "k2" });
    // 改名：等一会儿才有结果；名字里带「错」就失败
    const renameNode = (ref, text) =>
      new Promise((resolve, reject) =>
        setTimeout(() => {
          if (text.includes("错")) return reject(new Error("改名失败：连不上本机服务。"));
          note("rename", { ref, name: text });
          resolve();
        }, 150),
      );
    // 刷新：树换成一份新的（内容一样），看手动收起的卷会不会自己弹开
    const refreshTree = () => (side.tree = JSON.parse(JSON.stringify(side.tree)));
    const mapRefs = {};
    const drafts = reactive({ card: emptyDraft(), volume: emptyDraft(), dup: { premise: "一个梗概", name: "魔王军干部来了" }, busy: { premise: "正在建的这一张", name: "" }, book: emptyDraft() });
    const saveName = async (text) => {
      if (text.includes("错")) throw new Error("保存失败：名字里不能有「错」字（演示）。");
      name.value = text;
      note("save", text);
    };
    const demo = reactive({ id: "a", shown: true, hold: false, saved: [], query: "" });
    const saveDemo = async (id, text) => {
      await new Promise((resolve) => setTimeout(resolve, 150));
      if (text.includes("错")) throw new Error("保存失败：连不上本机服务。");
      demo.saved.push([id, text]);
    };
    const drop = async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
      if (open.value === "delete-fail") throw new Error("删除失败：这张卡正在推演，请先停止。");
      note("delete");
    };
    window.__demo = demo;
    window.__drafts = { hasDrafts, openDraftsOf };
    const maps = {
      showcase: routeDemo("15 步，各种记号", showcaseRoute(), { selected: "r3" }),
      redo: routeDemo("调整走向：正在重推的一段（点带黄圈的圆点换接回点）", makeRoute(9, { perZone: 3 }), {}),
      mini: routeDemo("收着（mode = mini）", makeRoute(15, { writtenUpTo: 6, perZone: 4 }), { mode: "mini" }),
      r36: routeDemo("36 步", makeRoute(36, { writtenUpTo: 20 })),
      r200: routeDemo("200 步", makeRoute(200, { writtenUpTo: 120 })),
      mini200: routeDemo("200 步，收着", makeRoute(200, { writtenUpTo: 120 }), { mode: "mini" }),
      pending: routeDemo("有一步在等选", makeRoute(6, { pendingLast: true, perZone: 3 })),
      thinking: routeDemo("AI 正在想", thinkingRoute()),
      noEvent: routeDemo("有几步没有变故", makeRoute(12, { noEventEvery: 3, perZone: 4 })),
      empty: routeDemo("空图", { steps: [], zones: [] }),
      volume: routeDemo("卷纲页：只看；中间和末尾有还没推演的卡；步号是卡内第几步；有「当前」线和终点", volumeRoute(), { readonly: true, showEmptyZones: true, meta: "9 步 · 5 张故事卡", end: { text: "把维兹的事问明白，债还上第一截。" }, now: { beforeStepId: "r5", label: "当前 · 第 4 章" }, origin: { title: "起点", sub: "这一卷开头，主角面临的问题", text: "身无分文，连冒险者登记费都交不起。" } }),
      lines40: routeDemo("40 条故事线", makeRoute(12, { perZone: 4, lines: MANY_LINES }), { lines: MANY_LINES, selected: "r2" }),
    };
    const origin = { text: "身无分文，连冒险者登记费都交不起。" };
    maps.redo.on.redo();
    const settings = reactive({ which: "full", tab: "providers", busy: null, outcome: null, data: null });
    if (open.value.startsWith("settings-")) [, settings.which, settings.tab] = open.value.split("-");
    const openSettings = (which, tab) => {
      Object.assign(settings, { which, tab, outcome: null, busy: null, data: JSON.parse(JSON.stringify(SETTINGS_CASES[which])) });
      open.value = "settings";
    };
    if (open.value.startsWith("settings-")) settings.data = JSON.parse(JSON.stringify(SETTINGS_CASES[settings.which]));
    // 演示：不发任何请求。密钥以 ok 开头算验证通过，别的一律「无效」；交出来的密钥不进记录
    const fakeConnect = ({ provider, key }) => {
      settings.busy = { where: "connect", provider };
      setTimeout(() => {
        const ok = key.startsWith("ok") || !settings.data.providers.find((p) => p.id === provider).needs_key;
        if (ok) Object.assign(settings.data.providers.find((p) => p.id === provider), { connected: true, has_key: true, key_tail: key.slice(-4) });
        Object.assign(settings, { busy: null, outcome: { where: "connect", provider, ok, text: ok ? "" : "验证失败：API 密钥无效，请检查后重试。" } });
      }, 400);
    };
    return {
      demo, saveDemo, drop, log, note, open, seg, sel, pop, name, pane, side, drafts, saveName, renameNode, refreshTree, maps, mapRefs, origin, settings, openSettings, SKILL_SHELF, STORAGE_CASES, fakeConnect, isDirty,
      SWATCHES, LINE_COLORS, LINES, MANY_LINES, TREE, LONG_TREE, BOOKS, SETTINGS_CASES, SETTINGS_FOLLOWING, SETTINGS_NO_CONTEXT, CREATE, REMOVE,
      OPTS: [{ value: "a", label: "甲" }, { value: "b", label: "乙" }, { value: "c", label: "丙", disabled: true }],
      SEL: [{ value: "a", label: "gemini-3.6-flash", note: "Google Gemini" }, { value: "b", label: "deepseek-chat", note: "DeepSeek" }, { value: "c", label: "一个名字特别特别特别长的模型名称用来看省略号", note: "自定义" }],
      MANY: Array.from({ length: 30 }, (_, i) => ({ value: i, label: "第 " + (i + 1) + " 项" })),
    };
  },
  template: `
  <div class="ui-root ui-on-card g-page">
    <h1>界面底座演示页</h1>

    <section class="g-sec" data-sec="tokens"><h2>颜色</h2>
      <div class="g-row"><div v-for="s in SWATCHES" :key="s" class="g-sw"><i :style="{ background: 'var(--ui-' + s + ')' }"></i>--ui-{{ s }}</div></div>
      <div class="g-row"><div v-for="c in LINE_COLORS" :key="c.name" class="g-sw"><i :style="{ background: c.color }"></i><span :style="{ color: c.ink, fontWeight: 700 }">{{ c.name }}{{ c.auto ? '' : '（不再分配）' }}</span></div></div>
    </section>

    <section class="g-sec" data-sec="buttons"><h2>按钮</h2>
      <div class="g-row">
        <div v-for="tone in ['card', 'paper']" :key="tone" class="g-case"><h3>{{ tone === 'card' ? '卡片页（.ui-on-card）' : '排版页（.ui-on-paper）' }}</h3>
          <div class="g-box" :class="tone === 'paper' ? 'ui-on-paper g-box--paper' : 'ui-on-card'">
            <button type="button" class="ui-b1" @click="note('click', '主按钮')">创建</button><button type="button" class="ui-b1" disabled>创建</button>
            <button type="button" class="ui-b2">取消</button><button type="button" class="ui-b2" disabled>取消</button>
            <button type="button" class="ui-ai">交给 AI</button><button type="button" class="ui-ai" disabled>交给 AI</button>
            <button type="button" class="ui-del">删除故事卡</button><button type="button" class="ui-del" disabled>正在删…</button>
            <button type="button" class="ui-b1 ui-b1--s">保存</button><button type="button" class="ui-b2 ui-b2--s">取消</button>
            <button type="button" class="ui-lk">查看 ›</button><button type="button" class="ui-lk" disabled>查看 ›</button>
            <button type="button" class="ui-lk ui-lk--gray">取消</button><button type="button" class="ui-lk ui-lk--del">移除</button><button type="button" class="ui-lk ui-lk--s">保存</button>
            <button type="button" class="ui-icon" aria-label="关闭">×</button><button type="button" class="ui-arr" aria-label="往前看">‹</button><button type="button" class="ui-arr" aria-label="往后看" disabled>›</button>
          </div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="tags"><h2>标签、胶囊、记号、线的颜色和名字</h2>
      <div class="g-row">
        <div class="g-case"><h3>标签</h3><div class="g-box">
          <span class="ui-kick">剧情路线图</span><span class="ui-pm">14 个变故 · 28 个未选选项</span>
          <span class="ui-kd">未写</span><span class="ui-kd ui-kd--hot">当前</span><span class="ui-kd ui-kd--ok">已完成</span><span class="ui-kd ui-kd--off">未分章</span>
          <span class="ui-kd ui-kd--err">出错</span><span class="ui-kd ui-kd--ai">AI 重推的</span><span class="ui-kd ui-kd--dark">调整了走向</span><span class="ui-kd ui-kd--s">小号</span>
        </div></div>
        <div class="g-case"><h3>胶囊（Capsule）</h3><div class="g-box" style="max-width:420px">
          <Capsule head="道具" name="魔王军戒指" @click="note('capsule')" /><Capsule head="人物" name="阿克娅" /><Capsule name="只有名字" />
          <Capsule head="设定" name="已经删掉的设定" gone /><Capsule head="地点" name="大号的" big /><Capsule head="设定" name="一个名字特别特别特别特别特别特别特别特别特别特别长的设定条目" />
        </div></div>
        <div class="g-case"><h3>结果记号（ResultMark）</h3><div class="g-box"><ResultMark kind="ok" />达成 <ResultMark kind="bad" />未达成 <ResultMark kind="up" />有利 <ResultMark kind="down" />不利</div></div>
        <div class="g-case"><h3>线（LineChip）：dot / bar / pill / tag，最后一个是无故事线</h3><div class="g-box" style="max-width:560px">
          <LineChip :line="LINES[0]" /><LineChip :line="LINES[3]" /><LineChip :line="LINES[0]" look="bar" />
          <LineChip :line="LINES[1]" look="pill" @click="note('line', LINES[1].id)" /><LineChip :line="LINES[2]" look="pill" on /><LineChip look="pill" /><LineChip :line="LINES[1]" look="tag" /><LineChip />
        </div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="controls"><h2>切换条、下拉、小窗、选线</h2>
      <div class="g-row">
        <div class="g-case"><h3>切换条（Segmented）</h3><div class="g-box"><Segmented v-model="seg" :options="OPTS" label="演示" /><Segmented v-model="seg" :options="OPTS" label="演示小号" small /></div></div>
        <div class="g-case"><h3>下拉（SelectMenu）：带框 / quiet / own / 禁用</h3><div class="g-box">
          <SelectMenu v-model="sel" :options="SEL" label="模型" style="width:230px" data-test="select" />
          <SelectMenu v-model="sel" :options="SEL" label="模型" look="quiet" style="width:200px" /><SelectMenu v-model="sel" :options="SEL" label="模型" look="own" style="width:200px" />
          <SelectMenu :options="SEL" label="模型" placeholder="尚未选择" disabled style="width:160px" />
        </div></div>
        <div class="g-case"><h3>小窗（Popover）</h3><div class="g-box">
          <Popover :open="pop" :width="240" menu label="演示小窗" @close="pop = false">
            <template #trigger><button type="button" class="ui-b2 ui-b2--s" data-test="popover" @click="pop = !pop">打开小窗</button></template>
            <span class="ui-pop__hint">点外面或按 Esc 收起</span><button type="button" class="ui-row" @click="pop = false">一行</button><button type="button" class="ui-row ui-row--on">选中的一行</button>
            <div class="ui-hr"></div><button type="button" class="ui-row ui-row--act">＋ 新建</button>
          </Popover></div></div>
        <div class="g-case"><h3>选线（LinePicker）：5 条</h3><div class="g-box g-box--col" style="width:260px"><LinePicker :lines="LINES" allow-none allow-new @pick="note('pick', $event)" @create="note('create', $event)" /></div></div>
        <div class="g-case"><h3>选线：40 条，先搜</h3><div class="g-box g-box--col" style="width:260px"><LinePicker :lines="MANY_LINES" :exclude="['m0']" @pick="note('pick', $event)" /></div></div>
      </div>
      <div class="g-case"><h3>下拉在一块会裁切的区域底部：往上开，放不下就压矮</h3>
        <div class="g-box g-bottom" style="overflow:hidden"><SelectMenu v-model="sel" :options="MANY" label="很多项" placeholder="30 项" style="width:200px" data-test="select-up" /></div></div>
    </section>

    <section class="g-sec" data-sec="inputs"><h2>输入框、原地改字</h2>
      <div class="g-row">
        <div class="g-case"><h3>输入框</h3><div class="g-box g-box--col" style="width:300px"><input class="ui-in" type="text" placeholder="普通" aria-label="普通">
          <input class="ui-in ui-in--work" type="text" value="作品里的名字用宋体" aria-label="宋体"><textarea class="ui-in" rows="2" aria-label="多行">多行</textarea><input class="ui-in ui-in--s" type="text" value="小号" aria-label="小号"></div></div>
        <div class="g-case"><h3>原地改字（EditInPlace）：失焦就存</h3><div class="g-box" style="width:300px"><EditInPlace keep="card:demo/name" :value="name" label="卡名" :save="saveName" work data-test="edit-blur" /></div></div>
        <div class="g-case"><h3>带「保存」「取消」，失焦不存（名字里带「错」会保存失败）</h3><div class="g-box" style="width:300px"><EditInPlace keep="card:demo/name2" :value="name" label="卡名" :save="saveName" buttons work data-test="edit-buttons" /></div></div>
        <div class="g-case" data-test="draft"><h3>没存的字（useDraft）：换一张卡、切走再回来</h3><div class="g-box g-box--col" style="width:300px">
          <button type="button" class="ui-b2 ui-b2--s" data-act="swap-card" @click="demo.id = demo.id === 'a' ? 'b' : 'a'">换一张卡</button>
          <button type="button" class="ui-b2 ui-b2--s" data-act="leave" @click="demo.shown = !demo.shown">切走／回来</button><DraftDemo v-if="demo.shown" :id="demo.id" :save="saveDemo" /></div></div>
        <div class="g-case"><h3>搜索框、提示条</h3><div class="g-box g-box--col" style="width:300px"><SearchBox v-model="demo.query" label="搜索" /><SearchBox v-model="demo.query" label="小号搜索" small />
          <Notice text="连不上本机的服务，这一步没有做成。" @close="note('notice')" /></div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="states"><h2>空、等待、出错（StateBlock）</h2>
      <div class="g-row">
        <div class="g-case"><h3>空</h3><div class="g-box" style="width:320px"><StateBlock kind="empty" text="还没有线。点右上「＋ 新建故事线」建第一条。"><button type="button" class="ui-b2 ui-b2--s">＋ 新建故事线</button></StateBlock></div></div>
        <div class="g-case"><h3>等待</h3><div class="g-box" style="width:220px"><StateBlock kind="loading" /></div></div>
        <div class="g-case"><h3>出错，能重试</h3><div class="g-box" style="width:420px"><StateBlock kind="error" text="读取失败：连不上本机服务。已有的内容不受影响。" @retry="note('retry')" /></div></div>
        <div class="g-case"><h3>出错，不能重试；很长的原因</h3><div class="g-box" style="width:320px"><StateBlock kind="error" text="生成中断：AI 额度已用完，已生成的 1200 字已保留。请到设置里检查服务商的余额以后，从中断处继续。" /></div></div>
        <div class="g-case"><h3>打不开的书（BrokenBook）</h3><div class="g-box g-box--paper ui-on-paper" style="width:520px"><BrokenBook name="旧稿：领主的日常" reason="这本书是第 22 版的格式，这一版软件打不开。需要先用旧版软件升级。"><button type="button" class="ui-lk ui-lk--s">打开文件夹</button></BrokenBook></div></div>
        <div class="g-case"><h3>一行里的</h3><div class="g-box" style="width:220px"><StateBlock kind="empty" text="无匹配结果" inline /></div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="frames"><h2>页头、内容｜聊天两块</h2>
      <div class="g-row">
        <div class="g-case" style="flex:1 1 560px"><h3>卡片页的页头</h3><div class="g-box g-box--col"><PageHeader crumb="为美好的世界献上祝福" title="线库" meta="进行中 4 条　已完结 1 条" closable close-label="收起内容" @close="note('close')"><button type="button" class="ui-b2 ui-b2--s">＋ 新建故事线</button></PageHeader></div></div>
        <div class="g-case" style="flex:1 1 560px"><h3>排版页的刊头；书名很长</h3><div class="g-box g-box--col g-box--paper ui-on-paper"><PageHeader paper crumb="一本书名特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别长的小说" title="总览" meta="全书已写 34 章，约 11 万字" /></div></div>
      </div>
      <div class="g-row">
        <div v-for="state in ['both', 'main', 'chat']" :key="state" class="g-case"><h3>TwoPane open = {{ state }}</h3>
          <div class="g-two"><TwoPane :open="state === 'both' ? pane : state" main-label="故事卡" @update:open="pane = $event; note('pane', $event)">
            <template #main><div class="ui-card g-fill">内容</div></template><template #chat><div class="ui-card g-fill">聊天</div></template></TwoPane></div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="sidebar"><h2>侧栏</h2>
      <div class="g-row">
        <div class="g-case"><h3>展开：当前是卷里的一张卡；有虚线占位、刚建好亮一下的一行</h3><div class="g-side" data-shot="sidebar">
          <Sidebar v-model:collapsed="side.collapsed" :book="BOOKS[0]" :books="BOOKS" :tree="side.tree" :current-id="side.current" default-model="gemini-3.6-flash" :draft="side.draft" :flash-id="side.flashId"
                   :rename="renameNode" @go="$event.startsWith('card:') && (side.current = $event.slice(5)); note('go', $event)" @shelf="note('shelf')" @remove="note('remove', $event)"
                   @add="note('add', $event)" @book="note('book', $event)" @new-book="note('new-book')" @settings="note('settings')" /></div></div>
        <div class="g-case"><h3>演示用的按钮</h3><div class="g-box g-box--col"><button type="button" class="ui-b2 ui-b2--s" data-act="refresh-tree" @click="refreshTree">刷新这棵树</button>
          <button type="button" class="ui-b2 ui-b2--s" data-act="flash-long" @click="side.flashId = 'x29'">在很长的那棵树末尾建好一张</button></div></div>
        <div class="g-case"><h3>收起</h3><div class="g-side"><Sidebar v-model:collapsed="side.min" :book="BOOKS[0]" :books="BOOKS" :tree="TREE" page="overview" default-model="gemini-3.6-flash"
                   @go="note('go', $event)" @add="note('add', $event)" @settings="note('settings')" /><div style="width:300px"></div></div></div>
        <div class="g-case"><h3>卡很多：只有「故事」那一段滚；没连模型；书没起名</h3><div class="g-side" data-test="long-side"><Sidebar :book="BOOKS[2]" :books="BOOKS" :tree="LONG_TREE" page="lines" :flash-id="side.flashId" /></div></div>
        <div class="g-case"><h3>一张卡都没有</h3><div class="g-side g-side--short"><Sidebar :book="BOOKS[1]" :books="BOOKS" :tree="[]" page="world" default-model="deepseek-chat" /></div></div>
        <div class="g-case"><h3>书架页的侧栏（ShelfNav）</h3><div class="g-side g-side--short"><ShelfNav :books="BOOKS" default-model="gemini-3.6-flash" @book="note('book', $event)" @new-book="note('new-book')" @settings="note('settings')" /></div></div>
        <div class="g-case"><h3>夜间（正文页）</h3><div class="g-side g-side--short ui-night"><Sidebar :book="BOOKS[0]" :books="BOOKS" :tree="TREE" page="read" default-model="gemini-3.6-flash" /></div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="forms"><h2>新建、删除</h2>
      <div class="g-row">
        <div class="g-case"><h3>新故事卡：从侧栏旁伸出（FormPopover + CreateForm），必填没填</h3><div class="g-form">
          <FormPopover :title="CREATE.card.title" :left="12" :top="8" :dirty="isDirty(drafts.card)" @close="note('close-form')">
            <CreateForm v-model="drafts.card" kind="card" :where="CREATE.whereVolume('第一卷 这个冒险者有点穷')" can-ai @submit="note('submit', $event)" @cancel="note('cancel')" @ai="note('ai')" />
          </FormPopover></div></div>
        <div class="g-case"><h3>新卷：重名只提醒</h3><div class="g-form">
          <FormPopover :title="CREATE.volume.title" :left="12" :top="8" dirty @close="note('close-form')">
            <CreateForm v-model="drafts.dup" kind="volume" :where="CREATE.whereEnd" :names="['魔王军干部来了']" @submit="note('submit', $event)" @cancel="note('cancel')" />
          </FormPopover></div></div>
        <div class="g-case"><h3>正在建；上一次失败的原因</h3><div class="g-form">
          <FormPopover :title="CREATE.card.title" :left="12" :top="8" dirty @close="note('close-form')">
            <CreateForm v-model="drafts.busy" kind="card" :where="CREATE.whereEnd" busy error="创建失败：连不上本机服务。填的内容还在。" />
          </FormPopover></div></div>
      </div>
      <div class="g-row"><div class="g-box">
        <button type="button" class="ui-b2" data-open="new-book" @click="open = 'new-book'">新建小说（居中的框）</button>
        <button type="button" class="ui-b2" data-open="delete" @click="open = 'delete'">删除确认</button>
        <button type="button" class="ui-b2" data-open="delete-fail" @click="open = 'delete-fail'">删除确认：删不掉</button>
      </div></div>
    </section>

    <section class="g-sec" data-sec="route"><h2>剧情路线图</h2>
      <div v-for="(m, key) in maps" :key="key" class="g-case" :data-map="key"><h3>{{ m.name }}</h3>
        <div v-if="key === 'pending' || key === 'redo' || key === 'r36'" class="g-row">
          <button v-if="key === 'pending'" type="button" class="ui-b2 ui-b2--s" data-act="grow" @click="m.on.grow()">AI 又推出一步</button>
          <button v-if="key === 'pending'" type="button" class="ui-b2 ui-b2--s" data-act="swap" @click="m.on.swap()">换成另一张卡</button>
          <button v-if="key === 'redo'" type="button" class="ui-b2 ui-b2--s" data-act="redo" @click="m.on.redo()">开／关「调整走向」</button>
          <button v-if="key === 'r36'" type="button" class="ui-b2 ui-b2--s" data-act="select-outside" @click="m.selected = 'r30'">从外面选中第 30 步</button>
          <button v-if="key === 'r36'" type="button" class="ui-b2 ui-b2--s" data-act="locate" @click="mapRefs[key].locate('r20')">定位到第 20 步（locate）</button>
        </div>
        <div class="g-map" :class="{ 'g-map--mini': m.mode === 'mini' }">
          <RouteMap :ref="(el) => (mapRefs[key] = el)" v-model:mode="m.mode" v-model:selected="m.selected" :route-id="m.routeId" :steps="m.steps" :zones="m.zones" :lines="m.lines"
                    :origin="m.origin || origin" :end="m.end" :now="m.now" :redo="m.redo" :readonly="m.readonly" :show-empty-zones="m.showEmptyZones" :meta="m.meta || ''"
                    :perform="async (a) => (note(a.type, { ...a, type: undefined }), m.perform(a))"
                    @rejoin="m.on.rejoin($event); note('rejoin', $event)" @zone="note('zone', $event)" @insert="note('insert', $event)" @go="note('go', $event)"
                    @switch="note('switch', $event)" @add-option="note('add-option', $event)" @go-edit="note('go-edit', $event)">
            <template v-if="key === 'volume'" #actions><button type="button" class="ui-lk ui-lk--s">查看阶段卡</button><button type="button" class="ui-lk ui-lk--s">打开故事卡 ›</button></template>
          </RouteMap>
        </div></div>
    </section>

    <section class="g-sec" data-sec="chatbar"><h2>聊天输入框下面一栏（ChatStatusBar）</h2>
      <div class="g-row">
        <div class="g-case"><h3>没连模型</h3><div class="g-box" style="width:396px"><ChatStatusBar :settings="SETTINGS_CASES.none" @more="note('more')" /></div></div>
        <div class="g-case"><h3>有思考强度，用了 62%</h3><div class="g-box" style="width:396px" data-test="chatbar"><ChatStatusBar :settings="SETTINGS_CASES.full" :used-tokens="650000"
          @model="note('model', $event)" @effort="note('effort', $event)" @more="note('more')" @compact="note('compact')" @new-chat="note('new-chat')" /></div></div>
        <div class="g-case"><h3>对话跟着默认模型</h3><div class="g-box" style="width:396px" data-test="chatbar-follow"><ChatStatusBar :settings="SETTINGS_FOLLOWING" :used-tokens="650000"
          @model="note('model', $event)" @effort="note('effort', $event)" /></div></div>
        <div class="g-case"><h3>用了 90%；只有一个模型</h3><div class="g-box" style="width:396px" data-test="chatbar-plain"><ChatStatusBar :settings="SETTINGS_CASES.one" :used-tokens="115200" /></div></div>
        <div class="g-case"><h3>不知道上下文长度；模型名很长</h3><div class="g-box" style="width:396px"><ChatStatusBar :settings="SETTINGS_NO_CONTEXT" :used-tokens="79000" @fill-context="note('fill-context')" /></div></div>
      </div>
    </section>

    <section class="g-sec" data-sec="settings"><h2>设置窗口（SettingsDialog）</h2>
      <div class="g-row"><div class="g-box">
        <template v-for="which in ['full', 'plain', 'one', 'none']" :key="which">
          <button v-for="tab in ['providers', 'tasks', 'storage']" :key="tab" type="button" class="ui-b2 ui-b2--s" :data-open="'settings-' + which + '-' + tab" @click="openSettings(which, tab)">
            {{ { full: '连了几家', plain: '默认模型不支持强度', one: '只有一个模型', none: '一家都没连' }[which] }} · {{ { providers: '服务商', tasks: '模型分配', storage: '存储' }[tab] }}</button>
        </template>
      </div></div>
    </section>

    <Dialog v-if="open === 'new-book'" :title="CREATE.book.title" :dirty="isDirty(drafts.book)" @close="open = ''">
      <CreateForm v-model="drafts.book" kind="book" :names="['领主的日常']" @submit="note('submit', $event); open = ''" @cancel="open = ''" />
    </Dialog>
    <ConfirmDialog v-if="open === 'delete'" title="删除「欠债三亿的冒险者」？" gone="这张故事卡的卡纲、6 张阶段卡、14 章正文" kept="世界观、故事线（归在它上面的步变回无故事线）"
                   :action="REMOVE.action.card" :note="REMOVE.final" :work="drop" @done="open = ''" @cancel="open = ''" />
    <ConfirmDialog v-if="open === 'delete-fail'" title="删除「一张名字特别特别特别特别特别特别特别特别特别特别特别特别长的故事卡」？" gone="这张故事卡的卡纲" :action="REMOVE.action.card" :note="REMOVE.final" :work="drop" @done="open = ''" @cancel="open = ''" />
    <SettingsDialog v-if="open.startsWith('settings')" :key="settings.which + settings.tab" :settings="settings.data" :storage="STORAGE_CASES[settings.which].storage" :change="STORAGE_CASES[settings.which].change" :start-page="settings.tab" :skills="SKILL_SHELF" :skill-actions="{}"
                    :busy="settings.busy" :outcome="settings.outcome" @close="open = ''" @connect="fakeConnect" @disconnect="note('disconnect', $event)" @refresh="note('refresh', $event)"
                    @add-model="note('add-model', $event)" @remove-model="note('remove-model', $event)" @default="note('default', $event)" @assign="note('assign', $event)"
                    @compact="note('compact', $event)" @open-folder="note('open-folder')" @pick-folder="note('pick-folder')" @give-folder="note('give-folder', $event)"
                    @move-books="note('move-books', $event)" @keep-folder="note('keep-folder')" />
    <pre class="g-log" aria-hidden="true">{{ log.join('\\n') }}</pre>
  </div>`,
};

installUiScale();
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
