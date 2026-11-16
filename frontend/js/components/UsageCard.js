import { computed } from "vue";
import { formatNumber } from "../format.js";

// 画布前三段的色；块多于三个时第四段起用书脊色
const SEGMENT_COLORS = ["var(--deep)", "var(--mid-green)", "var(--light-green)", "var(--spine)"];

export default {
  props: { usage: { type: Object, required: true } },
  setup(props) {
    const parts = computed(() => {
      const entries = Object.entries(props.usage.by_block).filter(([, n]) => n > 0);
      const total = entries.reduce((sum, [, n]) => sum + n, 0);
      return entries.map(([block, n], i) => ({
        block,
        n,
        pct: Math.round((n / total) * 100),
        color: SEGMENT_COLORS[Math.min(i, SEGMENT_COLORS.length - 1)],
      }));
    });
    const summary = computed(() => parts.value.map((p) => `${p.block} ${p.pct}%`).join("，"));
    return { parts, summary, formatNumber };
  },
  template: `
    <section class="aux__card usage" aria-label="token 用量">
      <div class="usage__head"><span class="usage__title">token 用量</span><span class="usage__when">今天</span></div>
      <div class="usage__main">
        <span class="num usage__today">{{ formatNumber(usage.today) }}</span>
        <span class="usage__total">这本书累计 {{ formatNumber(usage.total) }}</span>
      </div>
      <div v-if="parts.length" class="usage__split">
        <div class="usage__bar" :aria-label="'按块：' + summary">
          <span v-for="p in parts" :key="p.block" class="usage__seg" :style="{ flex: p.n, background: p.color }"></span>
        </div>
        <div class="usage__legend"><span v-for="p in parts" :key="p.block">{{ p.block }} {{ p.pct }}%</span></div>
      </div>
    </section>`,
};
