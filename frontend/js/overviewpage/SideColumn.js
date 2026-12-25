import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { lineInk } from "../ui/index.js";
import { OVER, bigNumber, bigText } from "./labels.js";
import { usageShares } from "./model.js";

const TONE = { world: "var(--ui-light-green)", push: "var(--ui-mid-green)", write: "var(--ui-deep)", chat: "var(--ui-disabled)" };

// 右边一栏：世界观、故事线、正文、token 用量。固定的四块，不该滚。
// 1080p 屏幕上只有约 790 高，「下一步」写两行时还要再少：放不下就收紧（数字挪到标题那一行，「最近改动」「最近更新」不显示）。
// 收不收由实际量出来的高度定，不按窗口高度猜；收紧了还放不下（窗口特别矮）才让它滚，不能让下面的看不见。
export default {
  props: { overview: { type: Object, required: true }, readChapter: { type: Number, default: 0 } },
  emits: ["go"],
  setup(props) {
    const today = computed(() => bigNumber(props.overview.usage.today));
    const shares = computed(() => usageShares(props.overview.usage.by_task));
    const root = ref(null);
    const fit = ref(""); // "" 平常｜tight 收紧｜scroll 收紧还放不下
    const overflows = () => root.value.scrollHeight > root.value.clientHeight + 1;
    async function measure() {
      for (const level of ["", "tight", "scroll"]) {
        fit.value = level;
        await nextTick();
        if (!root.value || !overflows()) return;
      }
    }
    let observer;
    onMounted(() => {
      observer = new ResizeObserver(measure); // 这一栏的高由外面给，收紧里面不会再触发它
      observer.observe(root.value);
    });
    onBeforeUnmount(() => observer.disconnect());
    watch(() => props.overview, measure, { deep: true });
    return { root, fit, today, shares, bigText, lineInk, OVER, TONE };
  },
  template: `
    <aside ref="root" class="op-side" :class="{ 'op-side--tight': fit, 'op-side--scroll': fit === 'scroll' }" :aria-label="OVER.side">
      <section class="op-block">
        <button type="button" class="op-block__head" @click="$emit('go', 'page:world')"><span class="ui-kick op-kick">{{ OVER.world }}</span><span class="ui-sp"></span><span class="op-block__go" aria-hidden="true">›</span></button>
        <div class="op-big"><b class="ui-num">{{ overview.world.count }}</b><span>{{ OVER.unit }}</span><span v-if="overview.world.pending" class="op-dot">{{ OVER.pending(overview.world.pending) }}</span></div>
        <div v-if="overview.world.last_changed" class="op-more"><span>{{ OVER.changed }}</span><span class="op-more__text ui-one" :title="overview.world.last_changed">{{ overview.world.last_changed }}</span></div>
      </section>
      <section class="op-block">
        <button type="button" class="op-block__head" @click="$emit('go', 'page:lines')"><span class="ui-kick op-kick">{{ OVER.lines }}</span><span class="ui-sp"></span><span class="op-block__go" aria-hidden="true">›</span></button>
        <div class="op-big"><b class="ui-num">{{ overview.lines.count }}</b><span>{{ OVER.unit }}</span><span v-if="overview.lines.open" class="op-note">{{ OVER.open(overview.lines.open) }}</span></div>
        <template v-if="overview.lines.recent.length"><div class="op-more"><span>{{ OVER.updated }}</span></div>
          <div v-for="l in overview.lines.recent.slice(0, 3)" :key="l.id" class="op-line"><span class="op-line__name ui-one" :title="l.name" :style="{ color: lineInk(l.color) }">{{ l.name }}</span>
            <i :style="{ background: l.color }"></i><span class="op-line__at">{{ OVER.atChapter(l.chapter_no) }}</span></div></template>
      </section>
      <section class="op-block">
        <button type="button" class="op-block__head" @click="$emit('go', 'page:read')"><span class="ui-kick op-kick">{{ OVER.read }}</span><span class="ui-sp"></span><span class="op-block__go" aria-hidden="true">›</span></button>
        <div v-if="overview.written_chapters" class="op-big"><span class="op-big__first">{{ OVER.wrote }}</span><b class="ui-num">{{ overview.written_chapters }}</b><span>{{ OVER.chapter }}</span>
          <span v-if="readChapter" class="op-note">{{ OVER.readAt(readChapter) }}</span><span class="ui-sp"></span><button type="button" class="ui-lk ui-lk--s op-read" @click="$emit('go', 'page:read')">{{ OVER.goRead }}</button></div>
        <div v-else class="op-big"><span class="op-note op-big__first">{{ OVER.unwritten }}</span></div>
      </section>
      <section class="op-block">
        <div class="op-block__head"><span class="ui-kick op-kick">{{ OVER.usage }}</span></div>
        <div class="op-big"><span class="op-big__first">{{ OVER.today }}</span><b class="ui-num">{{ today.value }}</b><span>{{ today.unit }}</span><span class="ui-sp"></span>
          <span class="op-note">{{ OVER.total(bigText(overview.usage.total)) }}</span></div>
        <template v-if="shares.length"><div class="op-bar" aria-hidden="true"><i v-for="s in shares" :key="s.key" :style="{ flex: s.share + ' 0 0', background: TONE[s.key] }"></i></div>
          <div class="op-legend"><span v-for="s in shares" :key="s.key"><i :style="{ background: TONE[s.key] }"></i>{{ OVER.tasks[s.key] }}<b class="ui-num">{{ s.share }}%</b></span></div></template>
      </section>
    </aside>`,
};
