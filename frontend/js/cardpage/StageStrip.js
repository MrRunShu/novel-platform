import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { COMMON, circled } from "../labels/base.js";
import LineCard from "../route/LineCard.js";
import { lineRuns } from "../route/layout.js";
import { useRoadCard, wheelSideways } from "../route/lineCardHover.js";
import { lineMap } from "../ui/index.js";
import StageTile from "./StageTile.js";
import { STRIP } from "./labels.js";
import { tileGrow } from "./model.js";

const CROWDED = 6; // 一张阶段卡的步多于这么多：一截太窄，只给占得下三截的线写名字（别的名字在线卡里看）

// 阶段卡那一行：标题行（剧情路线图开关、合并视图）、一排阶段卡、每张上面一条细路（一步一截，线色）、
// 两张之间发生的事、末尾的「＋ 阶段卡」。永远一行，放不下左右滑，滚轮改成横滚。
// 只画和交出意图：点一张发 pick，点细路上有颜色的一截发 line，线卡里点伏笔发 locate。合并视图只是换个看法，自己记。
export default {
  components: { LineCard, StageTile },
  props: {
    views: { type: Array, required: true }, // model.js 的 stageViews（草稿也排在里面，stage.state = "draft"）
    layout: { type: Object, required: true }, // 整张卡的路线排布（含草稿的步）
    lines: { type: Array, default: () => [] },
    stepNumbers: { type: Object, required: true }, // Map：步的 id → 第几步
    selectedId: { type: String, default: "" }, // 展开着的那一张；"new" = 正在加一张
    route: { type: String, default: "off" }, // 剧情路线图：off | mini | open
    compact: Boolean, // 下面有路线图或展开区：缩成一条
    review: Boolean, // 整张卡是 AI 推的、还没确认
    pushing: Boolean, // AI 正在推演：开关上写一句，让正在别处打字的作者知道
  },
  emits: ["pick", "add", "update:route", "line", "locate"],
  setup(props, { emit }) {
    const root = ref(null);
    const scroller = ref(null);
    const merged = ref(false);
    const motion = ref(""); // 刚切换合并／拆分时放一次动画
    const lineOf = computed(() => lineMap(props.lines));
    const road = reactive(useRoadCard(root, lineOf));
    const lineColors = computed(() => new Map(props.lines.map((l) => [l.id, l.color])));
    const cells = computed(() => {
      const seen = new Set();
      return props.views.map((view, i) => {
        const segs = lineRuns(view.steps.map((s) => s.step), seen);
        const prev = props.views[i - 1];
        const lastId = prev?.steps[prev.steps.length - 1]?.step.lineId || "";
        const firstId = view.steps[0]?.step.lineId || "";
        return {
          view,
          segs,
          grow: tileGrow(view.steps.length),
          flagRoom: prev ? Math.min(1, tileGrow(prev.steps.length) / tileGrow(view.steps.length)) : 1, // 小旗不能比两边窄的那一格还宽，不然和下一面叠
          edge: { "cp-cell--first": i === 0, "cp-cell--last": i === props.views.length - 1 },
          gap: i > 0 ? { event: (view.stage.leadIn || "").trim(), prevId: prev.stage.id, lineId: lastId && lastId === firstId ? lastId : "" } : null,
        };
      });
    });
    const canMerge = computed(() => props.views.length > 1);
    const blankCard = computed(() => !props.views.length);
    function toggleMerge() {
      merged.value = !merged.value;
      motion.value = merged.value ? "in" : "out";
    }
    // 展开的那一张、刚加出来的草稿要看得见：只横着挪这一排，不动页面别的地方
    function reveal() {
      const box = scroller.value;
      if (!box) return;
      const target = box.querySelector(".cp-tile--on") || box.querySelector(".cp-tile--draft");
      if (!target) return;
      const cell = target.closest(".cp-cell");
      const draftEnd = target.classList.contains("cp-tile--draft") ? box.scrollWidth : cell.offsetLeft + cell.offsetWidth;
      if (draftEnd > box.scrollLeft + box.clientWidth) box.scrollLeft = draftEnd - box.clientWidth;
      else if (cell.offsetLeft < box.scrollLeft) box.scrollLeft = cell.offsetLeft;
    }
    onMounted(reveal);
    watch(() => [props.selectedId, props.views.length], () => nextTick(reveal));
    const segClass = (seg) => ({
      "cp-seg--line": !!seg.lineId,
      "cp-seg--start": seg.starts,
      "cp-seg--end": seg.ends,
      "cp-seg--hot": !!seg.lineId && seg.lineId === road.hot,
      "cp-seg--dim": !!road.hot && seg.lineId !== road.hot,
    });
    const segStyle = (lineId) => (lineId ? { "--cp-lc": lineOf.value.get(lineId)?.color, "--cp-ink": lineOf.value.get(lineId)?.ink } : null);
    const nameOf = (lineId) => lineOf.value.get(lineId)?.name || "";
    return {
      root, scroller, merged, motion, road, CROWDED, cells, canMerge, blankCard, lineColors, toggleMerge, wheelSideways, segClass, segStyle, nameOf, STRIP,
      stepNo: (id) => props.stepNumbers.get(id),
      nextLabel: computed(() => circled(props.views.length + 1)), COMMON,
    };
  },
  template: `
    <div ref="root" class="cp-strip" :class="{ 'cp-strip--compact': compact, 'cp-strip--merged': merged, ['cp-strip--' + motion]: !!motion, 'cp-strip--few': views.length < 3 }">
      <div class="cp-strip__head">
        <span class="ui-kick">{{ STRIP.title }}</span>
        <span v-if="blankCard" class="ui-pm" data-needs="stage">{{ STRIP.start }}</span>
        <span v-if="review" class="ui-kd ui-kd--ai">{{ STRIP.review }}</span>
        <span class="ui-sp"></span>
        <button v-if="!blankCard || pushing" type="button" class="cp-switch" role="switch" :aria-checked="route !== 'off'" :class="{ 'cp-switch--on': route !== 'off' }"
                @click="$emit('update:route', route === 'off' ? 'mini' : 'off')"><i aria-hidden="true"></i>{{ COMMON.route }}<em v-if="pushing" class="ui-kd ui-kd--s ui-kd--ai">{{ STRIP.pushing }}</em></button>
        <button v-if="canMerge" type="button" class="ui-lk ui-lk--gray ui-lk--s" :aria-pressed="merged" @click="toggleMerge">{{ merged ? COMMON.splitView : COMMON.mergeView }}</button>
      </div>
      <div ref="scroller" class="cp-strip__scroll" data-scroll="row" @wheel="wheelSideways">
        <div class="cp-strip__row" @animationend="motion = ''">
          <template v-for="c in cells" :key="c.view.stage.id">
            <div v-if="c.gap" class="cp-gap" :class="{ 'cp-gap--event': c.gap.event }">
              <div class="cp-bar" @pointerleave="road.leave">
                <button type="button" class="cp-seg" :class="segClass({ lineId: c.gap.lineId })" :style="segStyle(c.gap.lineId)" tabindex="-1" aria-hidden="true"
                        @pointerenter="road.onRoad(c.gap.lineId, $event)" @click="c.gap.lineId && $emit('line', c.gap.lineId)"><i></i></button>
              </div>
              <button type="button" class="cp-gap__btn" :title="STRIP.gapTip" @click="$emit('pick', c.gap.prevId)">
                <span class="cp-gap__mark">
                  <svg class="cp-gap__arrow" width="16" height="12" viewBox="0 0 16 12" aria-hidden="true">
                    <path d="M1 6h13M10 2l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" /></svg>
                  <span v-if="c.gap.event" class="cp-gap__event">{{ c.gap.event }}</span>
                </span>
              </button>
            </div>
            <div class="cp-cell" :class="c.edge" :style="{ '--cp-grow': c.grow }">
              <div class="cp-bar" @pointerleave="road.leave">
                <button v-for="s in c.segs" :key="s.stepId" type="button" class="cp-seg" :class="segClass(s)" :style="segStyle(s.lineId)" :tabindex="s.starts ? 0 : -1"
                        :aria-label="s.lineId ? STRIP.lineTip(nameOf(s.lineId)) : null" :aria-hidden="s.lineId ? null : 'true'" :data-line="s.lineId || null"
                        @pointerenter="road.onRoad(s.lineId, $event)" @click="s.lineId && $emit('line', s.lineId)">
                  <span v-if="s.starts && !(c.segs.length > CROWDED && s.room < 3)" class="cp-seg__name" :class="{ 'cp-seg__name--again': s.again }" :style="{ '--cp-room': s.room }">{{ nameOf(s.lineId) }}</span><i></i></button>
              </div>
              <StageTile :view="c.view" :layout="layout" :line-colors="lineColors" :selected="c.view.stage.id === selectedId" @pick="$emit('pick', $event)" />
              <span v-if="merged && c.gap && c.gap.event" class="cp-flag" :style="{ '--cp-flag': c.flagRoom }">{{ c.gap.event }}</span>
            </div>
          </template>
          <div v-if="blankCard || selectedId === 'new'" class="cp-cell cp-cell--new" data-needs="stage">
            <div class="cp-bar"></div>
            <div class="cp-tile cp-tile--blank cp-tile--on cp-tile--ghost">
              <span class="cp-tile__meta"><span class="cp-tile__no">{{ nextLabel }}</span><span class="ui-sp"></span><span>{{ STRIP.blank }}</span></span>
              <span class="cp-tile__pic"><span class="cp-tile__plus" aria-hidden="true">＋</span></span>
              <span class="cp-tile__name cp-tile__name--empty">{{ STRIP.blankName }}</span>
            </div>
          </div>
          <div v-if="!blankCard" class="cp-cell cp-cell--add" data-needs="stage">
            <div class="cp-bar"></div>
            <button type="button" class="cp-add" :class="{ 'cp-add--on': selectedId === 'new' }" :title="STRIP.addTip" :aria-label="STRIP.addTip" @click="$emit('add')">
              <span class="cp-add__box" aria-hidden="true">＋</span><span class="cp-add__text">{{ STRIP.add }}</span></button>
          </div>
        </div>
      </div>
      <div v-if="road.card" class="rt cp-strip__linecard" :style="road.place" @pointerenter="road.stay" @pointerleave="road.leave">
        <LineCard :line="road.line" :pinned="road.card.pinned" :step-no="stepNo" @view="$emit('line', road.hot)" @locate="$emit('locate', $event)" />
      </div>
    </div>`,
};
