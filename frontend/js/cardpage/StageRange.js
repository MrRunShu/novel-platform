import { computed, onBeforeUnmount, ref } from "vue";
import { COMMON, STEP } from "../labels/base.js";
import { localPoint, useTask } from "../ui/index.js";
import { RANGE, STAGE } from "./labels.js";
import { rangeChange, rangeLimits } from "./model.js";

const SPARSE_OVER = 30; // 步多于这么多：刻度上每 5 步才标一个号

// 调整范围：整张故事卡的步排成一条刻度，拖两头的把手、点格子、按加减、直接打数字四种办法都行，五十步也不用滑。
// 自己记着改到哪了，点「应用」才交出去：apply({ first, last }) => Promise（第几步到第几步）。
// 第一张的开头、最后一张的结尾不能动；不能把相邻的一张整张吞掉。
export default {
  props: {
    views: { type: Array, required: true }, // 全部阶段卡（stageViews）
    index: { type: Number, required: true }, // 正在调的是第几张（从 0 数）
    apply: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const track = ref(null);
    const own = computed(() => props.views[props.index]);
    const original = computed(() => own.value.stepSpan);
    const limits = computed(() => rangeLimits(props.views, props.index));
    const all = computed(() => props.views.flatMap((v) => v.steps.map((s) => ({ ...s, stage: v }))));
    const lowest = computed(() => all.value[0].no);
    const total = computed(() => all.value.length);
    const first = ref(original.value.from);
    const last = ref(original.value.to);
    const { busy, error, run } = useTask();
    const clampFirst = (n) => Math.max(limits.value.minFirst, Math.min(Math.round(n) || 0, last.value));
    const clampLast = (n) => Math.min(limits.value.maxLast, Math.max(Math.round(n) || 0, first.value));
    const setFirst = (n) => !limits.value.fixedStart && (first.value = clampFirst(n));
    const setLast = (n) => !limits.value.fixedEnd && (last.value = clampLast(n));
    const inside = (no) => no >= first.value && no <= last.value;
    const pc = (no) => ((no - lowest.value) / total.value) * 100;
    const sparse = computed(() => total.value > SPARSE_OVER);
    const groups = computed(() => props.views.filter((v) => v.stepSpan).map((v) => ({ id: v.stage.id, label: v.label, name: v.stage.name, left: pc(v.stepSpan.from), width: (v.steps.length / total.value) * 100, me: v === own.value })));
    const change = computed(() => rangeChange(original.value, first.value, last.value));
    const dirty = computed(() => first.value !== original.value.from || last.value !== original.value.to);
    const summary = computed(() => {
      if (!dirty.value) return RANGE.unchanged;
      const say = (list, word) => (list.length ? word(list.map((r) => STAGE.steps(r.from, r.to)).join("、")) : "");
      return [say(change.value.takenIn, RANGE.takeIn), say(change.value.movedOut, RANGE.moveOut)].filter(Boolean).join("，") + RANGE.suffix;
    });
    // 边界和它前后各一步：让人看清哪几步进来、哪几步出去
    const around = (edge) => all.value.filter((s) => Math.abs(s.no - edge) <= 1);
    const headRows = computed(() => around(first.value));
    const tailRows = computed(() => around(last.value));
    const rowNote = (s) => (inside(s.no) ? STAGE.self : `${s.stage.label} ${s.stage.stage.name}`);

    // 点格子：离哪头近就挪哪头
    function pickCell(no) {
      const toFirst = Math.abs(no - first.value) <= Math.abs(no - last.value);
      if (toFirst && !limits.value.fixedStart) setFirst(no);
      else if (!limits.value.fixedEnd) setLast(no);
      else setFirst(no);
    }
    let dragging = "";
    function noAt(e) {
      const at = localPoint(track.value, e).x / track.value.offsetWidth;
      return lowest.value + at * total.value;
    }
    function onMove(e) {
      if (dragging === "first") setFirst(Math.round(noAt(e)));
      else if (dragging === "last") setLast(Math.round(noAt(e)) - 1);
    }
    function onUp() {
      dragging = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    }
    function startDrag(which, e) {
      if ((which === "first" && limits.value.fixedStart) || (which === "last" && limits.value.fixedEnd)) return;
      e.preventDefault();
      dragging = which;
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    }
    onBeforeUnmount(onUp);
    function onHandleKey(which, e) {
      const d = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
      if (!d) return;
      e.preventDefault();
      if (which === "first") setFirst(first.value + d);
      else setLast(last.value + d);
    }
    const submit = async () => dirty.value && (await run(() => props.apply({ first: first.value, last: last.value }))) && emit("cancel");
    return {
      track, all, limits, first, last, busy, error, sparse, groups, dirty, summary, headRows, tailRows, total,
      setFirst, setLast, inside, pc, rowNote, pickCell, startDrag, onHandleKey, submit, COMMON, RANGE, STAGE, STEP,
    };
  },
  template: `
    <div class="cp-range" data-scroll="list">
      <div class="cp-range__line">
        <span>{{ RANGE.from }}</span><span>{{ RANGE.nth }}</span>
        <button type="button" class="cp-range__btn" :disabled="limits.fixedStart || first <= limits.minFirst" :aria-label="RANGE.first + '：' + RANGE.less" @click="setFirst(first - 1)">−</button>
        <input class="cp-range__num" type="text" inputmode="numeric" :value="first" :disabled="limits.fixedStart" :aria-label="RANGE.first" :title="limits.fixedStart ? RANGE.fixedStart : null"
               @change="setFirst(Number($event.target.value)); $event.target.value = first">
        <button type="button" class="cp-range__btn" :disabled="limits.fixedStart || first >= last" :aria-label="RANGE.first + '：' + RANGE.more" @click="setFirst(first + 1)">＋</button>
        <span>{{ RANGE.step }}</span><span>{{ RANGE.to }}</span><span>{{ RANGE.nth }}</span>
        <button type="button" class="cp-range__btn" :disabled="limits.fixedEnd || last <= first" :aria-label="RANGE.last + '：' + RANGE.less" @click="setLast(last - 1)">−</button>
        <input class="cp-range__num" type="text" inputmode="numeric" :value="last" :disabled="limits.fixedEnd" :aria-label="RANGE.last" :title="limits.fixedEnd ? RANGE.fixedEnd : null"
               @change="setLast(Number($event.target.value)); $event.target.value = last">
        <button type="button" class="cp-range__btn" :disabled="limits.fixedEnd || last >= limits.maxLast" :aria-label="RANGE.last + '：' + RANGE.more" @click="setLast(last + 1)">＋</button>
        <span>{{ RANGE.step }}</span><span class="ui-pm">{{ RANGE.total(last - first + 1) }}</span>
      </div>

      <div ref="track" class="cp-range__track">
        <span v-for="g in groups" :key="g.id" class="cp-range__group" :class="{ 'cp-range__group--me': g.me }" :style="{ left: g.left + '%', width: g.width + '%' }">{{ g.label }} {{ g.name }}</span>
        <div class="cp-range__cells">
          <button v-for="s in all" :key="s.step.id" type="button" class="cp-range__cell" :class="{ 'cp-range__cell--in': inside(s.no) }" tabindex="-1" :title="STAGE.steps(s.no, s.no)" @click="pickCell(s.no)">
            <template v-if="!sparse || s.no % 5 === 0 || s.no === first || s.no === last">{{ s.no }}</template></button>
        </div>
        <i class="cp-range__sel" :style="{ left: pc(first) + '%', width: pc(last + 1) - pc(first) + '%' }"></i>
        <button type="button" class="cp-range__handle" :class="{ 'cp-range__handle--fixed': limits.fixedStart }" :style="{ left: pc(first) + '%' }" :aria-label="RANGE.handleStart"
                :title="limits.fixedStart ? RANGE.fixedStart : RANGE.handleStart" :disabled="limits.fixedStart" data-handle="first" @pointerdown="startDrag('first', $event)" @keydown="onHandleKey('first', $event)"></button>
        <button type="button" class="cp-range__handle" :class="{ 'cp-range__handle--fixed': limits.fixedEnd }" :style="{ left: pc(last + 1) + '%' }" :aria-label="RANGE.handleEnd"
                :title="limits.fixedEnd ? RANGE.fixedEnd : RANGE.handleEnd" :disabled="limits.fixedEnd" data-handle="last" @pointerdown="startDrag('last', $event)" @keydown="onHandleKey('last', $event)"></button>
      </div>

      <div class="cp-range__cols">
        <div v-for="col in [{ title: RANGE.head, rows: headRows }, { title: RANGE.tail, rows: tailRows }]" :key="col.title">
          <span class="cp-lab">{{ col.title }}</span>
          <div v-for="s in col.rows" :key="s.step.id" class="cp-range__row" :class="{ 'cp-range__row--in': inside(s.no) }">
            <span class="cp-range__rowno">{{ STAGE.stepNo(s.no) }}</span><span class="ui-one">{{ s.step.event || s.step.choice || STEP.noEvent }}</span><small class="ui-one">{{ rowNote(s) }}</small>
          </div>
        </div>
      </div>

      <div v-if="error" class="fm-warn" role="alert">{{ error }}</div>
      <div class="cp-range__foot">
        <span class="cp-range__summary">{{ summary }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-b2" :disabled="busy" @click="$emit('cancel')">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-b1" :disabled="!dirty || busy" @click="submit">{{ busy ? COMMON.busy : RANGE.apply }}</button>
      </div>
    </div>`,
};
