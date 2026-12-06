import { computed } from "vue";
import LineTags from "./LineTags.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";
import { linesPath } from "../../nodes.js";

// 总览最下一排的"故事线"卡：没完的线条数加最近三条，整张卡点进线库页（版式同 WorldCard / UsageCard 那一排）
export default {
  components: { LineTags },
  props: {
    novelId: { type: String, required: true },
    lines: { type: Object, required: true }, // /overview 的 lines：{open, recent: [{id, name, serial}], pending}
  },
  setup(props) {
    const to = computed(() => linesPath(props.novelId));
    const recent = computed(() => props.lines.recent.map((l) => ({ ...l, vars: lineVars(l.serial) })));
    return { to, recent, LINES };
  },
  template: `
    <router-link class="aux__card lines-card lit" :to="to" :aria-label="LINES.cardAria(lines.open)">
      <div class="usage__head"><span class="usage__title">{{ LINES.card }}</span><span class="usage__when">›</span></div>
      <div class="usage__main">
        <span class="num usage__today">{{ lines.open }}</span>
        <span class="usage__total">{{ LINES.openSuffix }}</span>
      </div>
      <div v-if="lines.pending > 0" class="lines-card__pending">{{ LINES.pendingNote(lines.pending) }}</div>
      <div class="lines-card__list">
        <span v-for="l in recent" :key="l.id" class="lines-card__item" :style="l.vars"><span class="lines-card__dot"></span><span class="lines-card__name">{{ l.name }}</span><LineTags :line="l" /></span>
        <span v-if="!recent.length" class="lines-card__none">{{ LINES.none }}</span>
      </div>
    </router-link>`,
};
