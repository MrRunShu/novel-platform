import { computed, nextTick, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { PICKED, ROUTE } from "../labels/route.js";
import { Glyph, LinePicker, Notice, ResultMark, StateBlock, refOf, useDismiss, useTask } from "../ui/index.js";
import RouteCanvas from "./RouteCanvas.js";
import RouteMini from "./RouteMini.js";
import StepPanel from "./StepPanel.js";
import { isContiguous, layoutRoute, pickSteps, stepNumber } from "./layout.js";

// 剧情路线图。故事卡页和卷纲页共用，数据全从外面传入。
// 要等结果的走 perform(动作) => Promise：做的时候别的先不能点，失败把原因写在标题行下面，选着的几步、打的字都还在。动作：
//   assign-line {stepIds, lineId|null}｜create-line {stepIds, name, intro}｜group-stage {stepIds}｜merge-stage {stageId}｜split-stage {stepId}
//   move-divider {stageId, from, beforeStepId}｜pick-option {stepId, index}｜mark-step {stepId, action}｜edit-step {stepId, field, value}
// 不用等的往外抛：go 去看某样东西（引用）｜zone 点了哪个分区｜insert switch add-option rejoin 要打开表单｜go-edit。
// 三种状态（mode）：off 完全不出现｜mini 一条 46 高的细路｜open 摊开。AI 开始推演时由页面把 mode 改成 open。
// 一步没有变故、一张卡还没推演，都照常画。
// 对外的方法：locate(stepId) 把图挪到那一步并让圆点闪几下（聊天里的「查看 ›」用）。
// 插槽：actions 标题行里放页面自己的按钮；panel 换掉右侧面板（「调整走向」「插入变故」的表单）。
export default {
  components: { Glyph, LinePicker, Notice, ResultMark, RouteCanvas, RouteMini, StateBlock, StepPanel },
  props: {
    mode: { type: String, default: "mini" },
    routeId: { type: String, default: "" }, // 这是哪张卡（哪一卷）的图。换了卡要换它：图从头看起，新卡的步不当成「刚长出来的」
    // 按先后排好的步：
    // { id, no?（显示成第几步；不给就按先后数，卷纲页给卡内第几步）, stageId, event, eventShort, choice, choiceShort,
    //   options: [没选的选项；pending 时是 AI 给的几条],
    //   result: { ok, text, tone: "good" | "bad" | null, extra } | null,
    //   lineId, extraLineIds, lineBy: "author" | "ai" | "review",
    //   written: true | false | null（null = 整张卡还没分章，路画实心）, chapters: "第 14–15 章",
    //   unconfirmed（AI 推的还没确认：路是黄的）, pending（AI 停在这里等作者选）, thinking（AI 正在想这一步）,
    //   unapproved（用到了还没批准的新内容）, mark: "affected" | "natural", badge: "changed" | "rejoined" | "mine" | "ai",
    //   refs: [{ ref, head, name }]（第一次出现的设定） }
    steps: { type: Array, required: true },
    zones: { type: Array, required: true }, // 分区（故事卡页是阶段卡，卷纲页是故事卡），按顺序：[{ id, no, name, premise, rewritePending }]
    lines: { type: Array, default: () => [] }, // [{ id, name, color, intro, seeds: [{ id, plantStepId, plantText, closeStepId, closeText }] }]
    origin: { type: Object, default: () => ({}) }, // { title, sub, text }：起点那几行字
    end: { type: Object, default: null }, // { title, sub, text }：右端的终点（卷纲页的完结条件）
    now: { type: Object, default: null }, // { beforeStepId, label }：「当前 · 第 63 章」的竖线，画在这一步前面
    // 调整走向时正在重推的一段：{ fromStepId（改了选择的那一步）, toStepId（接回哪一步；null = 后面全部重推）,
    //   candidates: [可以接回的步的 id], optionIndex（改走第几条没选的选项；自己新写的不给） }
    // 给了它：两头之间的步变淡、铺淡黄底；点带黄圈的圆点发 rejoin；不能选步、不出线卡、不能拖分界线
    redo: { type: Object, default: null },
    selected: { type: String, default: "" }, // 右侧面板开着的那一步
    seek: { type: Number, default: 0 }, // 变一次，就把图挪到 selected 那一步、闪几下
    activeZoneId: { type: String, default: "" }, // 亮哪个分区；不给就亮选中那一步所在的
    meta: { type: String, default: "" }, // 标题旁的统计字；不给就数「N 个变故 · N 个未选选项」
    readonly: Boolean, // 卷纲页：只看不改，不用给 perform
    perform: { type: Function, default: null },
    showEmptyZones: Boolean, // 没有步的分区也画出来（卷纲页：还没推演的卡）
  },
  emits: ["update:mode", "update:selected", "go", "zone", "insert", "switch", "add-option", "rejoin", "go-edit"],
  setup(props, { emit, expose }) {
    const canvas = ref(null);
    const head = ref(null);
    const legend = ref(false);
    const menu = ref(false);
    const picked = ref([]);
    const pickMode = ref(false);
    const { busy, error, run, clear } = useTask();
    const act = (type, more) => run(() => props.perform({ type, ...more }), type);
    let lastPick = "";
    let ownChoice = null; // 自己刚抛出去的选中：外面照着传回来时不用再把图挪过去
    useDismiss(head, () => legend.value || menu.value, () => (legend.value = menu.value = false));

    // 灰短线画几根只看没选的选项有几条
    const drawSteps = computed(() => props.steps.map((s) => ({ ...s, altCount: s.pending ? 0 : (s.options || []).length })));
    const layout = computed(() => layoutRoute(drawSteps.value, { zones: props.showEmptyZones ? props.zones.map((z) => z.id) : null }));
    const stats = computed(
      () => props.meta || ROUTE.stats(props.steps.filter((s) => s.event).length, props.steps.reduce((n, s) => n + (s.pending ? 0 : (s.options || []).length), 0)),
    );
    const selectedIndex = computed(() => props.steps.findIndex((s) => s.id === props.selected));
    const selectedStep = computed(() => props.steps[selectedIndex.value] || null);
    const selectedNo = computed(() => (selectedStep.value ? stepNumber(props.steps, selectedIndex.value) : 0));
    const zoneOf = (step) => props.zones.find((z) => z.id === step.stageId) || null;
    const firstInZone = computed(() => {
      const i = selectedIndex.value;
      return i <= 0 || props.steps[i - 1].stageId !== props.steps[i].stageId;
    });
    const contiguous = computed(() => isContiguous(layout.value, picked.value));
    const barOn = computed(() => !props.readonly && !props.redo && (picked.value.length > 1 || (pickMode.value && picked.value.length > 0)));

    function clearPicks() {
      picked.value = [];
      pickMode.value = false;
      menu.value = false;
    }
    function select(id) {
      ownChoice = id;
      emit("update:selected", id);
    }
    // 步没了（重推、删除）以后，选中里也不能留着它
    watch(() => props.steps.map((s) => s.id), (ids) => {
      picked.value = picked.value.filter((id) => ids.includes(id));
      if (!picked.value.length) pickMode.value = false;
    });
    // 换了一张图：选中的几步、没做成的原因都是上一张的，清掉
    watch(() => props.routeId, () => {
      clearPicks();
      clear();
    });
    function onStep({ id, range, add }) {
      if (add && !props.readonly) {
        // 面板正开着的那一步算作已经点过的第一步
        const base = picked.value.length ? picked.value : props.selected && props.selected !== id ? [props.selected] : [];
        picked.value = pickSteps(layout.value, base, lastPick || props.selected, id, range);
        lastPick = id;
        if (!picked.value.length) pickMode.value = false;
        select("");
        return;
      }
      clearPicks();
      select(props.selected === id ? "" : id);
    }
    function onJoin({ stepId }) {
      picked.value = [stepId];
      lastPick = stepId;
      pickMode.value = true;
      menu.value = true;
      select("");
    }
    // 外面选中的一步（聊天里点「查看」、阶段卡上点一步、从细路上点进来）：图挪过去放正中。
    // 自己在图上点的不动：那一步本来就在眼前
    watch(() => [props.selected, props.mode], ([id, mode], [, oldMode]) => {
      const own = id === ownChoice && mode === oldMode;
      ownChoice = null;
      if (id && mode === "open" && !own) nextTick(() => canvas.value?.showStep(id));
    }, { flush: "post" });
    watch(() => props.seek, () => props.selected && nextTick(() => canvas.value?.showStep(props.selected, true)), { flush: "post" });
    function openAt(stepId) {
      emit("update:mode", "open");
      emit("update:selected", stepId);
    }
    function locate(stepId) {
      if (props.mode !== "open") emit("update:mode", "open");
      nextTick(() => nextTick(() => canvas.value?.showStep(stepId, true)));
    }
    const actOnPicked = async (type, more = {}) => (await act(type, { stepIds: picked.value, ...more })) && clearPicks();
    const close = () => {
      clearPicks();
      select("");
      emit("update:mode", "mini");
    };
    expose({ locate });
    return {
      canvas, head, legend, menu, picked, pickMode, busy, error, act, clear, drawSteps, layout, stats, selectedStep, selectedNo, zoneOf, firstInZone, contiguous, barOn,
      onStep, onJoin, openAt, select, actOnPicked, close, clearPicks, refOf, ROUTE, PICKED, COMMON,
    };
  },
  template: `
    <RouteMini v-if="mode === 'mini'" :layout="layout" :steps="steps" :zones="zones" :lines="lines" :meta="stats"
               @open="$emit('update:mode', 'open')" @step="openAt" />
    <section v-else-if="mode === 'open'" class="ui-card rt rt-card" data-land :aria-label="COMMON.route">
      <div ref="head" class="rt-head">
        <span class="ui-kick">{{ COMMON.route }}</span><span class="ui-pm rt-head__meta">{{ stats }}</span>
        <span class="ui-popwrap">
          <button type="button" class="rt-legend-btn" :class="{ 'rt-legend-btn--on': legend }" :aria-expanded="legend" @click="legend = !legend; menu = false">{{ COMMON.legend }}</button>
          <div v-if="legend" class="ui-pop rt-legend" role="dialog" :aria-label="COMMON.legend">
            <b>{{ ROUTE.legendTitle }}</b>
            <div class="rt-legend__row"><span class="rt-legend__key"><i style="width:12px;height:12px;border-radius:50%;background:var(--ui-ink-3)"></i></span>{{ ROUTE.legendRows.dot }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><i style="width:22px;height:5px;border-radius:3px;background:var(--ui-faint-2)"></i></span>{{ ROUTE.legendRows.road }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><ResultMark kind="ok" /></span>{{ ROUTE.legendRows.ok }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><ResultMark kind="bad" /></span>{{ ROUTE.legendRows.bad }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><i style="width:16px;height:3px;border-radius:2px;background:#CBC6BA"></i></span>{{ ROUTE.legendRows.stub }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><i v-for="l in lines.slice(0, 3)" :key="l.id" style="width:12px;height:4px;border-radius:2px" :style="{ background: l.color }"></i>
              <i style="width:12px;height:4px;border-radius:2px;background:var(--ui-faint-2)"></i></span>{{ ROUTE.legendRows.color }}</div>
            <div class="rt-legend__row"><span class="rt-legend__key"><i style="width:22px;height:6px;box-sizing:border-box;border-radius:3px;border:1.5px solid var(--ui-faint-2);background:var(--ui-surface)"></i></span>{{ ROUTE.legendRows.hollow }}</div>
          </div>
        </span>
        <slot name="actions" />
        <div v-if="barOn" class="rt-picked" role="toolbar" :aria-label="PICKED.count(picked.length)">
          <span class="ui-pm">{{ PICKED.count(picked.length) }}</span><span class="rt-picked__hint">{{ PICKED.more }}</span>
          <span class="ui-popwrap">
            <button type="button" class="ui-b2 ui-b2--s" :aria-expanded="menu" @click="menu = !menu; legend = false">{{ PICKED.assign }}</button>
            <div v-if="menu" class="ui-pop rt-menu">
              <LinePicker :lines="lines" allow-none allow-new :busy="!!busy" @pick="actOnPicked('assign-line', { lineId: $event })" @create="actOnPicked('create-line', $event)" />
            </div>
          </span>
          <button type="button" class="ui-b2 ui-b2--s" :disabled="!!busy || !contiguous || picked.length < 2" @click="actOnPicked('group-stage')">{{ PICKED.group }}</button>
          <span v-if="!contiguous" class="rt-picked__hint">{{ PICKED.needContiguous }}</span>
          <button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="clearPicks">{{ COMMON.cancel }}</button>
        </div>
        <span class="ui-sp"></span>
        <button type="button" class="ui-arr" :aria-label="ROUTE.earlier" :title="ROUTE.earlier" @click="canvas?.shift(-1)">‹</button>
        <button type="button" class="ui-arr" :aria-label="ROUTE.later" :title="ROUTE.later" @click="canvas?.shift(1)">›</button>
        <button type="button" class="ui-icon" :aria-label="ROUTE.close" :title="ROUTE.close" @click="close"><Glyph name="close" /></button>
      </div>
      <Notice class="rt-notice-bar" :text="error" @close="clear" />
      <div class="rt-body">
        <StateBlock v-if="!steps.length && !layout.zones.length" class="rt-empty" kind="empty" :text="ROUTE.empty" />
        <RouteCanvas v-else ref="canvas" :layout="layout" :steps="drawSteps" :zones="zones" :lines="lines" :route-id="routeId" :origin="origin" :end="end" :now="now" :redo="redo"
                     :selected-id="selected" :picked-ids="picked" :pick-mode="pickMode" :active-zone-id="activeZoneId" :editable="!readonly"
                     @step="onStep" @zone="$emit('zone', $event)" @line="$emit('go', refOf('line', $event))" @insert="$emit('insert', $event)" @join="onJoin"
                     @option="act('pick-option', $event)" @move-divider="act('move-divider', $event)" @merge="act('merge-stage', $event)" @rejoin="$emit('rejoin', $event)" />
        <slot name="panel" :step="selectedStep">
          <StepPanel v-if="selectedStep" :step="selectedStep" :number="selectedNo" :zone="zoneOf(selectedStep)" :lines="lines" :first-in-zone="firstInZone" :readonly="readonly"
                     :perform="perform" :act="act" :busy="!!busy" @close="select('')" @zone="$emit('zone', $event)" @go="$emit('go', $event)"
                     @switch="$emit('switch', $event)" @add-option="$emit('add-option', $event)" @insert="$emit('insert', $event)" @go-edit="$emit('go-edit', $event)" />
        </slot>
      </div>
    </section>`,
};
