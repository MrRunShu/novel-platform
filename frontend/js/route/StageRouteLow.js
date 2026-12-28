import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { STAGE_ROUTE } from "../labels/stageRoute.js";
import { cut } from "./stageStory.js";
import { layoutLow } from "./stageLayout.js";

// 压矮的路线图：写正文、看正文时只留一条矮曲线，标出正在写或正在看的那一章。整条是一个按钮，点了回到大图。
export default {
  props: {
    story: { type: Object, required: true },
    lines: { type: Map, required: true },
    reading: { type: String, default: "" },
    lit: { type: Array, default: () => [] }, // 审核正亮着的几章
  },
  emits: ["open"],
  setup(props) {
    const box = ref(null);
    const width = ref(0);
    const watcher = new ResizeObserver(() => box.value && (width.value = box.value.clientWidth));
    onMounted(() => {
      width.value = box.value.clientWidth;
      watcher.observe(box.value);
    });
    onBeforeUnmount(() => watcher.disconnect());
    const map = computed(() => (width.value ? layoutLow(props.story, width.value, props.reading, props.lit) : null));
    const busy = (c) => c.state === "writing" || c.state === "broken";
    return { box, map, busy, cut, STAGE_ROUTE };
  },
  template: `
    <button ref="box" type="button" class="sr-low" :data-tip="STAGE_ROUTE.backToBig" :aria-label="STAGE_ROUTE.backToBig" @click="$emit('open')">
      <template v-if="map">
        <svg aria-hidden="true">
          <path v-if="map.lit" class="sr-low__lit" :d="map.lit.d" />
          <path v-for="(r, i) in map.roads" :key="i" :d="r.d" class="sr-low__road" :class="{ 'sr-low__road--todo': !r.done }" :style="{ stroke: lines.get(r.lineId)?.color }" />
          <circle class="sr-low__start" :cx="map.start.x" :cy="map.start.y" r="4" />
          <rect v-for="t in map.turns" :key="t.id" class="sr-low__turn" :x="t.x - 5" :y="t.y - 5" width="10" height="10" rx="1.5" :transform="'rotate(45 ' + t.x + ' ' + t.y + ')'" />
          <circle v-if="map.lit?.only" class="sr-low__only" :cx="map.lit.only.x" :cy="map.lit.only.y" r="6" />
          <circle v-if="map.now" class="sr-low__now" :class="{ 'sr-low__now--busy': busy(map.now.chapter) }" :cx="map.now.x" :cy="map.now.y" r="6" />
        </svg>
        <span v-for="l in map.labels" :key="l.stage.id" class="sr-low__stage" :style="{ left: l.x + 'px' }">{{ STAGE_ROUTE.circled(l.stage.no) }} {{ cut(l.stage.name, 6) }}</span>
        <span v-if="map.now" class="sr-low__word" :class="{ 'sr-low__word--busy': busy(map.now.chapter) }" :style="{ left: map.now.textX + 'px', top: map.now.textY + 'px' }">{{ STAGE_ROUTE.lowNow[map.now.chapter.state](map.now.chapter.no) }}</span>
      </template>
    </button>`,
};
