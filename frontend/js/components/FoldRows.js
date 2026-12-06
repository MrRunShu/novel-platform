import { computed, reactive } from "vue";
import Icon from "./Icon.js";

// "小标题：内容"每行一项的设定（故事引擎、大纲）：每项一行折叠行，节名 + 一句话摘要 + 向下箭头，点开看全文。
// 不是这个格式的行（标题行、没有冒号的行）当普通段落，一行一段，所以单个换行不会被并成一整段。
const LABEL_LINE = /^\s*(?:[-*]\s+)?\**([^：:#\n]{1,12}?)\**\s*[：:]\s*(.*)$/;

export function parseFoldLines(text) {
  return text
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      const m = line.match(LABEL_LINE);
      return m ? { title: m[1].trim(), body: m[2].replace(/^\*+|\*+$/g, "").trim() } : { plain: line.trim() };
    });
}

export default {
  components: { Icon },
  props: {
    text: { type: String, default: "" },
    label: { type: String, default: "各节" },
    allOpen: Boolean, // 整页展开态：每一节都摊开，不用再点
  },
  setup(props) {
    const open = reactive({});
    const rows = computed(() => parseFoldLines(props.text));
    const isOpen = (i) => props.allOpen || !!open[i];
    return { rows, open, isOpen };
  },
  template: `
    <div class="folds" role="list" :aria-label="label">
      <template v-for="(r, i) in rows" :key="i">
        <div v-if="r.title" class="folds__row" role="listitem">
          <button type="button" class="folds__head" :aria-expanded="isOpen(i)" @click.stop="open[i] = !open[i]" :disabled="allOpen" @dblclick.stop>
            <span class="folds__title">{{ r.title }}</span>
            <span class="folds__peek" :class="{ 'folds__peek--hidden': isOpen(i) }">{{ r.body }}</span>
            <span v-if="!allOpen" class="folds__chev" :class="{ 'folds__chev--open': isOpen(i) }"><Icon name="down" :size="14" /></span>
          </button>
          <p v-if="isOpen(i)" class="folds__body">{{ r.body }}</p>
        </div>
        <p v-else class="folds__plain">{{ r.plain }}</p>
      </template>
    </div>`,
};
