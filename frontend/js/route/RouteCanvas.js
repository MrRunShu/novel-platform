import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON, STEP } from "../labels/base.js";
import { ROUTE } from "../labels/route.js";
import { NO_LINE_COLOR, lineMap, localPoint } from "../ui/index.js";
import LineCard from "./LineCard.js";
import RouteLayer from "./RouteLayer.js";
import RouteOverlay from "./RouteOverlay.js";
import StageDivider from "./StageDivider.js";
import { GEO, panOffset, placeLineCard, roadState, roadY, stepNumber } from "./layout.js";
import { useLineCardHover } from "./lineCardHover.js";

const PULSE_FOR = 3200; // 定位到某一步时圆点闪多久
const GROW_FOR = 1200; // 新来的步的生长动画留多久
const SHIFT = 520; // ‹ › 一次挪多少
const EDGE = 64; // 要看得见的圆点离窗口边至少这么远
const PLANE_HALF = 152; // 图在窗口里上下居中：.rt-plane 的 margin-top
const END_ROOM = 200; // 右端「终点」那几行字占的宽度

let instances = 0; // 一页上可能有几张图，SVG 里的 id 不能撞

// 摊开的那张图的外壳：左右移动、分区底色、分界线、线卡。路和圆点在 RouteLayer，选中的记号在 RouteOverlay。
// 排布（layout）由外面算好传进来；选中、悬停都不改排布，所以图的宽高不会因为点了一下而变。
export default {
  components: { LineCard, RouteLayer, RouteOverlay, StageDivider },
  props: {
    layout: { type: Object, required: true },
    steps: { type: Array, required: true },
    zones: { type: Array, required: true },
    lines: { type: Array, required: true },
    routeId: { type: String, default: "" }, // 这是哪张卡（哪一卷）的图：换了就整张重来，不当成新长出来的步
    origin: { type: Object, default: null },
    end: { type: Object, default: null }, // { title, sub, text }：右端的终点
    now: { type: Object, default: null }, // { beforeStepId, label }：「当前 · 第 N 章」的竖线，画在这一步前面
    redo: { type: Object, default: null }, // { fromStepId, toStepId | null, candidates: [步的 id], optionIndex }：调整走向时正在重推的一段
    selectedId: { type: String, default: "" },
    pickedIds: { type: Array, default: () => [] },
    pickMode: Boolean,
    activeZoneId: { type: String, default: "" },
    editable: Boolean,
  },
  emits: ["step", "zone", "line", "insert", "join", "option", "move-divider", "merge", "rejoin"],
  setup(props, { emit, expose }) {
    const uid = "rt-tail-" + ++instances;
    const view = ref(null);
    const cardEl = ref(null);
    const atEl = ref(null);
    const size = reactive({ width: 0, height: 0 });
    const left = ref(0); // 图上哪个 x 在窗口左边缘。记左边而不是正中：右侧面板一开窗口变窄，图不该跟着挪
    const hitId = ref("");
    const fresh = reactive(new Set());
    const hover = useLineCardHover();
    const card = hover.card;
    let observer = null;
    let hitTimer = 0;
    let growTimer = 0;
    let known = new Set(props.steps.map((s) => s.id));

    const trackWidth = computed(() => Math.max(props.layout.width + (props.end ? END_ROOM : 0), size.width));
    const pan = computed(() => Math.max(Math.min(0, size.width - trackWidth.value), Math.min(0, -left.value)));
    const centerOn = (x) => (left.value = -panOffset(x, trackWidth.value, size.width));
    const lineOf = computed(() => lineMap(props.lines));
    const zoneOf = computed(() => new Map(props.zones.map((z) => [z.id, z])));
    const numbers = computed(() => props.steps.map((_, i) => stepNumber(props.steps, i)));
    const numberOf = computed(() => new Map(props.steps.map((s, i) => [s.id, numbers.value[i]])));
    const indexOf = computed(() => new Map(props.steps.map((s, i) => [s.id, i])));

    // 只跟排布和步的内容有关的那部分画面
    const draw = computed(() => {
      const { nodes, tail } = props.layout;
      const groups = new Map();
      // 一段路 = 前一步的选择和结果：归前一步、跟前一步的颜色和写没写；第一个圆点前面那段归第一步。
      // after = 在这段路上插入变故会排在哪一步后面（第一段是 null：排在最前）
      const put = (owner, after, entry) => {
        const key = owner.lineId && lineOf.value.has(owner.lineId) ? owner.lineId : "g:" + owner.id;
        if (!groups.has(key)) {
          const line = lineOf.value.get(owner.lineId);
          groups.set(key, { key, line: line || null, color: line ? line.color : NO_LINE_COLOR, roads: [] });
        }
        groups.get(key).roads.push({ ...entry, ownerId: owner.id, afterStepId: after ? after.id : null, state: roadState(owner) });
      };
      nodes.forEach((n, i) => put(props.steps[i - 1] || props.steps[i], props.steps[i - 1] || null, { d: n.path, x1: n.roadFrom, y1: n.yFrom, x2: n.x, y2: n.y, into: n.id }));
      const last = props.steps[nodes.length - 1];
      if (tail) put(last, last, { d: tail.path, x1: tail.from, y1: tail.yFrom, x2: tail.to, y2: tail.y, into: "", tail: true });
      const caps = [];
      const labels = [];
      nodes.forEach((n, i) => {
        const step = props.steps[i];
        if (n.captionBox) caps.push({ owner: props.steps[i - 1], box: n.captionBox, cap: n.roadCaption, grow: n.id });
        const extra = (step.extraLineIds || []).map((id) => lineOf.value.get(id)).filter(Boolean);
        const height = 6 + (n.line1 ? 20 : 0) + 21 + ((step.badge ? 1 : 0) + extra.length) * 24;
        if (n.hasEvent) labels.push({ node: n, step, extra, box: { x: n.x - n.labelWidth / 2, y: n.y - 13 - height - (step.mark ? 24 : 0), width: n.labelWidth, height } });
      });
      if (tail) caps.push({ owner: last, box: tail.captionBox, cap: tail.caption, grow: "" });
      return { groups: [...groups.values()], caps, labels };
    });

    // 正在重推的一段：两头之间的步变淡，铺一条淡黄的底
    const NO_REDO = { dimmed: new Set(), candidates: new Set(), band: null, rejoinId: "", switching: null };
    const redoView = computed(() => {
      const from = props.redo ? indexOf.value.get(props.redo.fromStepId) : null;
      if (from == null) return NO_REDO;
      const to = props.redo.toStepId ? indexOf.value.get(props.redo.toStepId) : props.steps.length;
      const nodes = props.layout.nodes;
      const xa = nodes[from].x;
      const xb = to < nodes.length ? nodes[to].x : props.layout.width - 20;
      return {
        dimmed: new Set(nodes.slice(from + 1, to).map((n) => n.id)),
        candidates: new Set(props.redo.candidates || []),
        band: { left: xa + 22, width: Math.max(0, xb - xa - 44), text: ROUTE.redo(to - from - 1) },
        rejoinId: props.redo.toStepId || "",
        switching: props.redo.optionIndex == null ? null : { stepId: props.redo.fromStepId, index: props.redo.optionIndex },
      };
    });

    const activeZone = computed(() => props.activeZoneId || props.steps[indexOf.value.get(props.selectedId)]?.stageId || "");
    const zoneBands = computed(() =>
      props.layout.zones.map((z) => {
        const width = z.last ? trackWidth.value - z.x : z.width;
        return { ...z, width, meta: zoneOf.value.get(z.id) || { id: z.id, name: "" }, nameShift: Math.max(0, Math.min(-pan.value - z.x, Math.max(0, width - 150))) };
      }),
    );
    const originBox = computed(() => {
      const o = props.layout.origin;
      return { x: o.x, y: o.y, textTop: Math.max(36, o.y - 84), shift: Math.max(0, Math.min(-pan.value, 70)) };
    });
    const endBox = computed(() => {
      const { tail, nodes, width } = props.layout;
      const y = tail ? tail.y : nodes.length ? nodes[nodes.length - 1].y : props.layout.origin.y;
      return { x: width - 16, y, textTop: Math.max(36, Math.min(y - 40, GEO.height - 110)) };
    });
    const nowLine = computed(() => {
      const node = props.now && props.layout.nodes[indexOf.value.get(props.now.beforeStepId)];
      if (!node) return null;
      const x = Math.round(node.x - node.labelWidth / 2 - 9);
      return { x, bottom: roadY(node.roadFrom, node.yFrom, node.x, node.y, x), label: props.now.label };
    });
    const dividerNames = (d) => {
      const tag = (id) => {
        const zone = zoneOf.value.get(id) || {};
        return ((zone.no || "") + " " + (zone.name || COMMON.unnamed)).trim();
      };
      return { left: tag(props.layout.nodes[d.beforeIndex - 1].stageId), right: tag(d.stageId) };
    };
    const movable = computed(() => props.layout.dividers.filter((d) => d.movable).map((d) => ({ divider: d, names: dividerNames(d) })));
    const cardLine = computed(() => (card.value && card.value.data.lineId ? lineOf.value.get(card.value.data.lineId) : null));
    const pinnedKey = computed(() => (card.value && card.value.pinned ? card.value.key : ""));

    // ---- 左右移动 ----
    const shift = (dir) => (left.value = Math.max(0, Math.min(trackWidth.value - size.width, -pan.value + dir * SHIFT)));
    const nodeOf = (id) => props.layout.nodes[indexOf.value.get(id)];
    // 把一步挪到窗口正中；pulse：圆点闪几下
    function showStep(id, pulse = false) {
      const node = nodeOf(id);
      if (!node) return;
      centerOn(node.ask ? (node.x + node.ask.x + node.ask.width) / 2 : node.x); // 带着选项的，圆点和小窗一起放正中
      if (!pulse) return;
      hitId.value = id;
      clearTimeout(hitTimer);
      hitTimer = setTimeout(() => (hitId.value = ""), PULSE_FOR);
    }
    // 只在看不见的时候挪，而且只挪到刚好看得见：点靠边的圆点图不乱动
    function keepVisible(id) {
      const node = nodeOf(id);
      if (!node || !size.width) return;
      const at = node.x + pan.value;
      if (at < EDGE) left.value = Math.max(0, node.x - EDGE);
      else if (at > size.width - EDGE) left.value = node.x - size.width + EDGE;
    }
    // 右侧面板一开，窗口变窄，选中的那一步可能被挤出去
    watch(() => size.width, () => props.selectedId && keepVisible(props.selectedId));

    // ---- 新来的步；换了一张图 ----
    // 一打开先看 AI 停着的地方，没有就看「当前」
    const startAt = () => showStep(props.steps.find((s) => s.pending || s.thinking)?.id || props.now?.beforeStepId);
    watch(() => props.routeId, () => {
      known = new Set(props.steps.map((s) => s.id));
      fresh.clear();
      hover.close();
      hitId.value = "";
      left.value = 0;
      nextTick(startAt);
    });
    watch(() => props.steps.map((s) => s.id), (ids) => {
      const added = ids.filter((id) => !known.has(id));
      known = new Set(ids);
      if (!added.length) return;
      added.forEach((id) => fresh.add(id));
      clearTimeout(growTimer);
      growTimer = setTimeout(() => fresh.clear(), GROW_FOR);
      showStep(added[added.length - 1]); // 图跟着新长出来的那一步走
    }, { flush: "post" });

    // 步先长出来，选项后到：到了再把图挪一次，小窗才不会被右边切掉
    watch(() => props.steps.find((s) => s.pending)?.id, (id) => id && showStep(id), { flush: "post" });

    // ---- 线卡 ----
    const planeTop = () => size.height / 2 - PLANE_HALF;
    const toView = (box) => ({ x: box.x + pan.value, y: box.y + planeTop(), width: box.width, height: box.height });
    function moveAt(road, e) {
      if (!atEl.value || !card.value || card.value.pinned) return;
      const x = localPoint(view.value, e).x - pan.value;
      const t = Math.max(0.1, Math.min(0.9, (x - road.x1) / (road.x2 - road.x1)));
      const px = road.x1 + (road.x2 - road.x1) * t;
      atEl.value.style.left = px + "px";
      atEl.value.style.top = roadY(road.x1, road.y1, road.x2, road.y2, px) + "px";
    }
    async function enterRoad(group, road, e) {
      if (props.pickMode || props.redo || e.shiftKey || e.ctrlKey || e.metaKey) return hover.stay();
      const mouse = localPoint(view.value, e);
      const data = { lineId: group.line ? group.line.id : "", stepId: road.ownerId, afterStepId: road.afterStepId };
      await hover.enter(group.key, data, () => {
        const el = cardEl.value.$el;
        const labels = [...draw.value.labels.map((l) => l.box), ...draw.value.caps.map((c) => c.box)].map(toView);
        return placeLineCard(mouse, { width: el.offsetWidth, height: el.offsetHeight }, { x: 0, y: 0, width: size.width, height: size.height }, labels);
      });
      // 没固定以前，插入点和要插在哪一步后面都跟着鼠标停的那一段走
      if (card.value && !card.value.pinned) Object.assign(card.value.data, data);
      moveAt(road, e);
    }
    function clickRoad(group, road, e) {
      if (props.redo) return;
      if (props.pickMode || e.shiftKey || e.ctrlKey || e.metaKey) return emit("step", { id: road.ownerId, range: e.shiftKey, add: true });
      if (group.line) emit("line", group.line.id);
      else emit("step", { id: road.ownerId, range: false, add: false });
    }
    function cardDo(event) {
      const data = card.value.data;
      hover.close();
      if (event === "insert") emit("insert", { afterStepId: data.afterStepId });
      else if (event === "join") emit("join", { stepId: data.stepId });
      else emit("line", data.lineId);
    }
    const locate = (stepId) => showStep(stepId, true);
    function clickStep(id, e) {
      // 调整走向时点圆点是挑接回点，不是选步
      if (props.redo) return redoView.value.candidates.has(id) && emit("rejoin", { stepId: id });
      emit("step", { id, range: e.shiftKey, add: props.pickMode || e.shiftKey || e.ctrlKey || e.metaKey });
    }
    // 用键盘走到窗口外的圆点：图跟过去。鼠标点的不算（那一步本来就看得见，不许动）
    const focusStep = (id, e) => e.target.matches(":focus-visible") && keepVisible(id);

    const measure = () => Object.assign(size, { width: view.value.clientWidth, height: view.value.clientHeight });
    onMounted(() => {
      measure(); // 宽度要先有，不然下面算出来的「正中」是按 0 宽算的
      observer = new ResizeObserver(measure);
      observer.observe(view.value);
      startAt();
    });
    onBeforeUnmount(() => {
      observer?.disconnect();
      clearTimeout(hitTimer);
      clearTimeout(growTimer);
    });
    expose({ shift, showStep, keepVisible });

    return {
      uid, view, cardEl, atEl, size, pan, trackWidth, draw, redoView, activeZone, zoneBands, originBox, endBox, nowLine, movable, card, cardLine, pinnedKey,
      hitId, fresh, numbers, numberOf, lineOf, hover, enterRoad, moveAt, clickRoad, cardDo, locate, clickStep, focusStep, GEO, COMMON, ROUTE, STEP,
    };
  },
  template: `
    <div ref="view" class="rt-view" :class="{ 'rt-view--pinned': !!pinnedKey && !!cardLine, 'rt-view--pick': pickMode }">
      <div class="rt-track" :style="{ width: trackWidth + 'px', transform: 'translateX(' + pan + 'px)' }">
        <div v-for="z in zoneBands" :key="z.id" class="rt-zone" :style="{ left: z.x + 'px', width: z.width + 'px' }"
             :class="{ 'rt-zone--alt': z.index % 2, 'rt-zone--on': z.id === activeZone, 'rt-zone--empty': z.empty, 'rt-zone--rewrite': z.meta.rewritePending }">
          <button type="button" class="rt-zone__name" :title="z.meta.name" @click="$emit('zone', z.id)">
            <span :style="{ marginLeft: z.nameShift + 'px' }"><b v-if="z.meta.no">{{ z.meta.no }}</b>{{ z.meta.name || COMMON.unnamed }}<i v-if="z.meta.rewritePending" class="rt-zone__wait"> · {{ ROUTE.rewritePending }}</i></span>
          </button>
          <div v-if="z.empty" class="rt-zone__blank" :style="{ width: GEO.emptyZone - 28 + 'px' }"><b>{{ STEP.unpushed }}</b><span v-if="z.meta.premise">{{ z.meta.premise }}</span></div>
        </div>
        <div v-if="nowLine" class="rt-now" :style="{ left: nowLine.x + 'px', height: 'calc(50% - ' + (184 - nowLine.bottom) + 'px)' }"><span>{{ nowLine.label }}</span></div>
        <template v-if="editable && !redo">
          <StageDivider v-for="m in movable" :key="m.divider.beforeStep" :layout="layout" :divider="m.divider" :names="m.names" :numbers="numbers"
                        :flip="m.divider.x + pan > size.width - 300" @move="$emit('move-divider', $event)" @merge="$emit('merge', $event)" />
        </template>
        <template v-if="redoView.band">
          <i class="rt-redo" :style="{ left: redoView.band.left + 'px', width: redoView.band.width + 'px' }"></i>
          <span class="rt-redo-flag" :style="{ left: redoView.band.left + 12 + 'px' }">{{ redoView.band.text }}</span>
        </template>
        <div class="rt-plane" :class="{ 'rt-plane--busy': !!selectedId || !!redo }">
          <div v-if="origin" class="rt-origin-text" :style="{ left: '30px', top: originBox.textTop + 'px', width: GEO.x0 - 50 + 'px', marginLeft: originBox.shift + 'px' }">
            <b>{{ origin.title || ROUTE.origin }}</b><em>{{ origin.sub || ROUTE.originSub }}</em><span>{{ origin.text }}</span>
          </div>
          <i v-if="origin" class="rt-origin" :style="{ left: originBox.x + 'px', top: originBox.y + 'px' }"></i>
          <template v-if="end">
            <i class="rt-end" :style="{ left: endBox.x + 'px', top: endBox.y + 'px' }"></i>
            <div class="rt-end-text" :style="{ left: endBox.x + 16 + 'px', top: endBox.textTop + 'px' }"><b>{{ end.title || ROUTE.end }}</b><em>{{ end.sub || ROUTE.endSub }}</em><span>{{ end.text }}</span></div>
          </template>
          <RouteOverlay :layout="layout" :draw="draw" :width="trackWidth" :selected-id="selectedId" :picked-ids="pickedIds" :pinned-key="pinnedKey" :switching="redoView.switching" />
          <RouteLayer :layout="layout" :steps="steps" :draw="draw" :line-of="lineOf" :numbers="numbers" :width="trackWidth" :fresh="fresh" :hit-id="hitId"
                      :dimmed="redoView.dimmed" :candidates="redoView.candidates" :rejoin-id="redoView.rejoinId" :uid="uid"
                      @step="clickStep" @focus-step="focusStep" @option="$emit('option', $event)"
                      @road-enter="enterRoad" @road-move="moveAt" @road-leave="hover.leave" @road-click="clickRoad" />
          <i v-if="card && editable" ref="atEl" class="rt-at" :style="{ visibility: card.placed ? 'visible' : 'hidden' }"></i>
        </div>
      </div>
      <LineCard v-if="card" ref="cardEl" :line="cardLine" :pinned="card.pinned" :editable="editable" :step-no="(id) => numberOf.get(id)"
                :style="{ left: card.x + 'px', top: card.y + 'px', visibility: card.placed ? 'visible' : 'hidden' }"
                @pointerenter="hover.stay" @pointerleave="hover.leave" @insert="cardDo('insert')" @join="cardDo('join')" @view="cardDo('line')" @locate="locate" />
    </div>`,
};
