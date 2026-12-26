import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON, STEP } from "../labels/base.js";
import LineCard from "../route/LineCard.js";
import { clipPolygon } from "../route/layout.js";
import { useRoadCard, wheelSideways } from "../route/lineCardHover.js";
import { Glyph, lineMap, refOf } from "../ui/index.js";
import { CARDS, VOLUME } from "./labels.js";
import { stripCells } from "./volumeModel.js";

const MANY_CHAPTERS = 20; // 章再多，小方块会撑好几行：改成一条进度条

// 一章一个小方块，写完的填上
const ChapterBar = {
  props: { chapters: { type: Object, required: true } },
  setup: () => ({ MANY_CHAPTERS, CARDS }),
  template: `
    <span v-if="chapters.total <= MANY_CHAPTERS" class="vp-chapters" role="img" :aria-label="CARDS.chapterBar(chapters.done, chapters.total)">
      <i v-for="n in chapters.total" :key="n" :class="{ 'vp-wrote': n <= chapters.done }"></i></span>
    <span v-else class="vp-bar" role="img" :aria-label="CARDS.chapterBar(chapters.done, chapters.total)" :title="CARDS.chapterBar(chapters.done, chapters.total)">
      <i :style="{ width: (chapters.done / chapters.total) * 100 + '%' }"></i></span>`,
};

const MANY_CARDS = 5; // 合并视图里卡多于这么多，只留名字和小图

// 一排格子，永远一行，放不下左右滑：故事卡那一排，和点开一张以后的阶段卡那一排，都用它。
// 每格：顶上一截细路（故事线）、序号和章、小图（起伏）、名字、一句话、章的小方块；格子之间是转折。
// groups：[{ id, no, name, note, steps, writtenSteps, chapters }]，没有步 = 未推演。
// 发 pick(id)；点线发 go（引用）；滑动后发 visible([看得到的 id])。方法 slideTo(id) 滑到那一格。
export default {
  components: { ChapterBar, Glyph, LineCard },
  props: {
    groups: { type: Array, required: true },
    lines: { type: Array, required: true },
    selected: { type: [String, Number], default: "" },
    current: { type: [String, Number], default: "" }, // 正在写的那一格
    fresh: { type: [String, Number], default: "" }, // 刚建好，亮一下
    merged: Boolean, // 合并视图：缝收拢，分界上写转折
    small: Boolean, // 阶段卡那一排矮一点
    ghost: { type: String, default: null }, // 正在新建：末尾一格虚线，里面是打到一半的字
    canAdd: Boolean,
    tip: { type: String, default: "" },
    stepNo: { type: Function, required: true },
  },
  emits: ["pick", "add", "go", "locate", "visible"],
  setup(props, { emit, expose }) {
    const root = ref(null);
    const scroller = ref(null);
    const wasMerged = ref(false);
    const grow = (group) => Math.max(3, group.steps.length);
    const cells = computed(() => stripCells(props.groups));
    // 小旗不能比两边窄的那一格还宽，不然和下一面叠
    const flagRoom = (i) => Math.min(1, i ? grow(props.groups[i - 1]) / grow(props.groups[i]) : 1);
    // 一格里写到第几章、几步
    const extent = ({ chapters, steps }) => (chapters?.total ? COMMON.chaptersShort(chapters.first, chapters.last) : steps.length ? COMMON.steps(steps.length) : "");
    const lineOf = computed(() => lineMap(props.lines));
    const road = reactive(useRoadCard(root, lineOf));
    const color = (lineId) => lineOf.value.get(lineId)?.color || null;
    const dotStyle = (d) => {
      const c = color(d.lineId) || "var(--ui-ink-3)";
      return { left: d.x + "%", top: d.y + "%", ...(d.written ? { background: c } : { background: "var(--ui-surface)", border: "2.5px solid " + c }) };
    };

    // ---- 左右滑 ----
    let seenTimer = 0;
    function onScroll() {
      clearTimeout(seenTimer);
      seenTimer = setTimeout(reportVisible, 80);
    }
    function reportVisible() {
      const el = scroller.value;
      if (!el) return;
      const box = el.getBoundingClientRect();
      const ids = [...el.querySelectorAll("[data-cell]")].filter((c) => {
        const r = c.getBoundingClientRect();
        const middle = r.left + r.width / 2;
        return middle > box.left && middle < box.right;
      });
      emit("visible", ids.map((c) => c.dataset.cell));
    }
    async function slideTo(id, smooth = true) {
      await nextTick();
      const el = scroller.value;
      const cell = [...(el?.querySelectorAll("[data-cell]") || [])].find((c) => c.dataset.cell === String(id));
      if (!cell) return;
      const still = !smooth || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      el.scrollTo({ left: cell.offsetLeft - Math.max(24, (el.clientWidth - cell.offsetWidth) / 2), behavior: still ? "auto" : "smooth" });
      reportVisible();
    }
    onMounted(() => {
      if (props.current) slideTo(props.current, false);
      else reportVisible();
    });
    onBeforeUnmount(() => clearTimeout(seenTimer));
    watch(() => props.groups.map((g) => g.id).join(), () => nextTick(reportVisible));
    watch(() => props.merged, (now) => ((wasMerged.value = !now), road.close()));
    watch(() => props.ghost !== null, (now) => now && nextTick(() => (scroller.value.scrollLeft = scroller.value.scrollWidth)));

    const openLine = (lineId) => {
      road.close();
      emit("go", refOf("line", lineId));
    };
    expose({ slideTo });
    return { root, scroller, wasMerged, road, cells, grow, flagRoom, extent, lineOf, color, dotStyle, onScroll, wheelSideways, openLine, clipPolygon, MANY_CARDS, CARDS, VOLUME, STEP, COMMON };
  },
  template: `
    <div ref="root" class="vp-strip" :class="{ 'vp-merged': merged, 'vp-split': wasMerged && !merged, 'vp-many': groups.length > MANY_CARDS, 'vp-small': small }">
      <div ref="scroller" class="vp-scroll" data-scroll @scroll="onScroll" @wheel="wheelSideways"><div class="vp-row">
        <template v-for="(c, i) in cells" :key="c.group.id">
          <div v-if="c.turn" class="vp-turn" :class="{ 'vp-join': !c.turn.step }">
            <div class="vp-road">
              <button v-if="c.turn.segment && c.turn.segment.lineId" type="button" class="vp-seg vp-line" :class="{ 'vp-dimmed': road.hot && road.hot !== c.turn.segment.lineId }"
                      :style="{ '--vp-line': color(c.turn.segment.lineId) }" tabindex="-1" :aria-label="CARDS.lineTip(lineOf.get(c.turn.segment.lineId)?.name)"
                      @pointerenter="road.onRoad(c.turn.segment.lineId, $event)" @pointerleave="road.leave()" @click="openLine(c.turn.segment.lineId)"><i></i></button>
              <span v-else class="vp-seg"><i></i></span></div>
            <div class="vp-turnbody" :title="c.turn.step ? CARDS.turnTip(c.turn.step.event, c.turn.step.choice) : CARDS.noTurn">
              <span class="vp-turnmark"><template v-if="c.turn.step"><i class="vp-star" :style="{ background: color(c.turn.step.lineId) }"></i><span class="vp-turnname">{{ c.turn.event }}</span></template>
                <i v-else class="vp-dots"></i></span>
              <span v-if="c.turn.choice" class="vp-choice"><Glyph name="bent" :size="14" /><span>{{ c.turn.choice }}</span></span></div>
          </div>
          <div class="vp-cell" :class="{ 'vp-blank': !c.group.steps.length }" :style="{ '--vp-grow': grow(c.group) }" :data-cell="c.group.id">
            <div class="vp-road">
              <component :is="s.lineId ? 'button' : 'span'" v-for="s in c.segments" :key="s.stepId" :type="s.lineId ? 'button' : null" class="vp-seg"
                         :class="{ 'vp-line': s.lineId, 'vp-first': s.starts, 'vp-last': s.ends, 'vp-dimmed': road.hot && s.lineId && road.hot !== s.lineId, 'vp-lit': s.lineId && road.hot === s.lineId }"
                         :style="s.lineId ? { '--vp-line': color(s.lineId) } : null" :title="s.lineId ? null : CARDS.noLine" :aria-label="s.lineId ? CARDS.lineTip(lineOf.get(s.lineId)?.name) : null"
                         @pointerenter="road.onRoad(s.lineId, $event)" @pointerleave="road.leave()" @click="s.lineId && openLine(s.lineId)">
                <span v-if="s.starts" class="vp-linename" :class="{ 'vp-again': s.again }" :style="{ maxWidth: 'calc(' + s.room * 100 + '% - 3px)' }">{{ lineOf.get(s.lineId)?.name }}</span><i></i></component>
              <span v-if="!c.segments.length" class="vp-seg"><i></i></span></div>
            <button type="button" class="vp-card" :class="{ 'vp-cur': c.group.id === current, 'vp-sel': c.group.id === selected && !merged, 'vp-fresh': c.group.id === fresh }"
                    :title="(c.group.name || c.group.label || VOLUME.unnamed) + ' · ' + (c.group.steps.length ? tip : CARDS.tipUnpushed)" :aria-pressed="c.group.id === selected" @click="$emit('pick', c.group.id)">
              <span class="vp-cardhead"><span class="vp-no">{{ c.group.no }}</span><span class="ui-sp"></span><span v-if="extent(c.group)">{{ extent(c.group) }}</span></span>
              <span class="vp-pic">
                <template v-if="c.group.steps.length">
                  <i class="vp-shape" :style="{ clipPath: clipPolygon(c.shape) }"></i><i v-if="c.written.length" class="vp-shape vp-done" :style="{ clipPath: clipPolygon(c.written) }"></i>
                  <i v-for="d in c.dividers" :key="d" class="vp-divider" :style="{ left: d + '%' }"></i><i v-for="d in c.dots" :key="d.id" class="vp-dot" :style="dotStyle(d)"></i>
                  <span v-if="c.group.id === current" class="vp-now">{{ COMMON.current }}</span></template>
                <span v-else class="vp-blanktext">{{ STEP.unpushed }}</span></span>
              <span class="vp-name" :class="{ 'vp-unnamed': !c.group.name }">{{ c.group.name || c.group.note || c.group.label || VOLUME.unnamed }}</span>
              <span v-if="c.group.name && c.group.note" class="vp-note">{{ c.group.note }}</span>
              <ChapterBar v-if="c.group.chapters && c.group.chapters.total" :chapters="c.group.chapters" />
            </button>
            <span v-if="merged && c.turn && c.turn.step" class="vp-flag" :style="{ background: color(c.turn.step.lineId), '--vp-flag': flagRoom(i) }">{{ c.turn.event }}</span>
          </div>
        </template>
        <div v-if="ghost !== null" class="vp-cell vp-blank vp-ghost"><div class="vp-road"><span class="vp-seg"><i></i></span></div>
          <div class="vp-card"><span class="vp-cardhead"></span><span class="vp-pic"><span class="vp-blanktext">{{ CARDS.draft }}</span></span><span class="vp-name vp-unnamed">{{ ghost || CARDS.draftText }}</span></div></div>
        <div v-else-if="canAdd && !merged" class="vp-cell vp-plus" :class="{ 'vp-firstcard': !groups.length }"><div class="vp-road"></div>
          <button type="button" class="vp-card" @click="$emit('add')"><span class="vp-cardhead"></span><span class="vp-pic"><span class="vp-blanktext">＋</span></span>
            <span class="vp-name">{{ groups.length ? CARDS.addCell : CARDS.addFirst }}</span></button></div>
      </div></div>
      <LineCard v-if="road.line" :line="road.line" :pinned="road.card.pinned" :step-no="stepNo" :style="road.place"
                @pointerenter="road.stay" @pointerleave="road.leave" @view="openLine(road.hot)" @locate="$emit('locate', $event)" />
    </div>`,
};
