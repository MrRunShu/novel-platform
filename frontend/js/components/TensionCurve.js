import { computed, ref } from "vue";
import { LABELS } from "../labels.js";

// 张力小曲线：一章一个点，手写 SVG 折线（只是一条线，不值得引入图表库）。
// 0 分是"没填"，不画点也不连线；一个非零分都没有就整个不显示。
// 每个点都能用键盘聚焦；悬停或聚焦时在曲线右边写出"第 N 章 · M 分"。
const L = LABELS.focus.curve;
const STEP = 28; // 相邻两章的横向间距
const PAD = 6; // 两端留的边，点的圆圈不被裁
const HEIGHT = 30;
const MAX_SCORE = 5;

export default {
  props: {
    chapters: { type: Array, required: true }, // [{id, position, tension}]
  },
  setup(props) {
    const width = computed(() => Math.max(60, (props.chapters.length - 1) * STEP + PAD * 2));
    const points = computed(() =>
      props.chapters
        .map((c, i) => ({ id: c.id, position: c.position, score: c.tension ?? 0, x: PAD + i * STEP }))
        .filter((p) => p.score > 0)
        .map((p) => ({ ...p, y: PAD + ((MAX_SCORE - p.score) / (MAX_SCORE - 1)) * (HEIGHT - PAD * 2), text: L.point(p.position, p.score) })),
    );
    const line = computed(() => points.value.map((p) => `${p.x},${p.y}`).join(" "));
    const active = ref(null);
    return { L, width, height: HEIGHT, points, line, active };
  },
  template: `
    <div v-if="points.length" class="tz-curve">
      <span class="tz-curve__k">{{ L.label }}</span>
      <svg :width="width" :height="height" :viewBox="'0 0 ' + width + ' ' + height" role="group" :aria-label="L.aria" @mouseleave="active = null">
        <polyline :points="line" class="tz-curve__line" />
        <circle v-for="p in points" :key="p.id" :cx="p.x" :cy="p.y" r="4" class="tz-curve__dot" tabindex="0" role="img" :aria-label="p.text"
                @mouseenter="active = p" @focus="active = p" @blur="active = null" />
      </svg>
      <span class="tz-curve__tip" role="status">{{ active?.text }}</span>
    </div>`,
};
