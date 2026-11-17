import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { nodePath } from "../nodes.js";

const WINDOW = 3; // 时间线永远只显示这么多站
const ENTER_MS = 1200; // 进场动画放完的时间，之后才演"补完一站"
const HOLD_MS = 2000; // 5/5 后停一下再叠化成已补完

// 补完中：五段环 + 三站时间线。before 是上次看到时已完成的站 id：本次多出来的站在进场后再演一遍"补完一站"
export default {
  props: {
    novelId: { type: String, required: true },
    steps: { type: Array, required: true },
    before: { type: Array, required: true },
  },
  emits: ["complete"],
  setup(props, { emit }) {
    const total = computed(() => props.steps.length);
    const shown = ref(new Set(props.before.filter((id) => props.steps.some((s) => s.id === id && s.done))));
    const entering = ref(true);
    const tip = ref(-1);
    const timers = [];
    const later = (fn, ms) => timers.push(setTimeout(fn, ms));

    const isDone = (s) => shown.value.has(s.id);
    const doneCount = computed(() => props.steps.filter(isDone).length);
    const currentIdx = computed(() => props.steps.findIndex((s) => !isDone(s)));
    const remain = computed(() => total.value - doneCount.value);

    // 当前站的前一站到后一站；第一站时是当前加后两站，靠后时是最后三站
    const windowStart = (current) => Math.max(0, Math.min((current < 0 ? total.value : current) - 1, total.value - WINDOW));
    const start = computed(() => windowStart(currentIdx.value));
    const rows = computed(() => props.steps.slice(start.value, start.value + WINDOW));
    const stateOf = (s) => (isDone(s) ? "done" : s.id === props.steps[currentIdx.value]?.id ? "current" : "later");

    function sync() {
      const now = new Set(props.steps.filter((s) => s.done).map((s) => s.id));
      shown.value = now;
      if (now.size === total.value) later(() => emit("complete"), HOLD_MS);
    }
    onMounted(() => later(() => {
      entering.value = false;
      sync();
    }, ENTER_MS));
    watch(() => props.steps.map((s) => s.done).join(), () => !entering.value && sync());
    onBeforeUnmount(() => timers.forEach(clearTimeout));

    // 环：照画布 viewBox 132、r=56、五段从 -80° 起每段转 72°。动画延迟与画布一致（按站序号，不按窗口位置）
    const rotate = (i) => `${-80 + (i * 360) / total.value}deg`;
    const segDelay = (i) => `${i <= 2 ? i * 0.15 : 0.3}s`;
    const markDelay = (i) => `${i < 2 ? 0.3 + i * 0.15 : 0.5}s`;
    const lineDelay = (i) => `${0.2 + i * 0.15}s`;
    const winCls = computed(() => "win" + (doneCount.value % 2));
    const href = "#" + nodePath(props.novelId, "world");

    return { total, doneCount, remain, rows, start, stateOf, tip, rotate, segDelay, markDelay, lineDelay, winCls, href };
  },
  template: `
    <div class="prog">
      <div class="glow glow--a glow--prog"></div>
      <div class="ring">
        <svg class="ring__svg" viewBox="0 0 132 132" aria-hidden="true">
          <circle v-for="(s, i) in steps" :key="'t' + s.id" class="ring__seg" cx="66" cy="66" r="56" :style="{ '--rot': rotate(i) }" />
          <circle v-for="(s, i) in steps" :key="'f' + s.id" class="ring__seg" :class="'ring__seg--' + stateOf(s)" v-show="stateOf(s) !== 'later'"
                  cx="66" cy="66" r="56" :style="{ '--rot': rotate(i), '--d': segDelay(i) }" />
          <circle v-for="(s, i) in steps" :key="'h' + s.id" class="ring__seg ring__seg--hit" cx="66" cy="66" r="56" :style="{ '--rot': rotate(i) }"
                  @mouseenter="tip = i" @mouseleave="tip = -1" />
        </svg>
        <div class="ring__center">
          <template v-if="tip >= 0">
            <span class="ring__tip">第 {{ tip + 1 }} 站</span>
            <span class="ring__tip">{{ steps[tip].title }}</span>
          </template>
          <template v-else>
            <span class="num ring__num">{{ doneCount }}<span class="ring__total">/{{ total }}</span></span>
            <span class="ring__left">{{ remain ? '还差 ' + remain + ' 站' : '全部补完' }}</span>
          </template>
        </div>
      </div>
      <ul class="tl" :class="winCls">
        <li v-for="(s, k) in rows" :key="s.id">
          <a class="tl__link" :href="href">
            <span v-if="k < rows.length - 1" class="tl__line" :class="{ 'tl__line--done': stateOf(s) === 'done' }" :style="{ '--ld': lineDelay(start + k) }"></span>
            <span class="tl__mark" :class="'tl__mark--' + stateOf(s)" :style="{ '--d': markDelay(start + k) }">{{ stateOf(s) === 'done' ? '✓' : '' }}</span>
            <span class="tl__text">
              <span class="tl__title" :class="'tl__title--' + stateOf(s)" :title="s.title"><span class="sr-only">{{ stateOf(s) === 'done' ? '已完成：' : '' }}</span>{{ s.title }}</span>
              <span class="tl__intro" :title="s.intro">{{ s.intro }}</span>
            </span>
            <span v-if="stateOf(s) === 'current'" class="tl__go">继续</span>
          </a>
        </li>
      </ul>
    </div>`,
};
