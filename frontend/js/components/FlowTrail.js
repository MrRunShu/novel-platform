import { reactive } from "vue";
import { LABELS } from "../labels.js";

// 过去了的卡：就是对话里的一段灰色文字（行的整理见 flowRows.js）。长的先只露开头几行，可以展开。
// 展开状态按行的 key 记在这里，行随消息列表重画也不会收回去。
const FOLD_LINES = 5;
const FOLD_CHARS = 120;

export default {
  props: { rows: { type: Array, required: true } },
  setup() {
    const open = reactive({});
    const long = (row) => row.lines.length > FOLD_LINES || row.lines.join("").length > FOLD_CHARS;
    return { open, long, L: LABELS.suggest };
  },
  template: `
    <div class="trail" role="list" aria-label="过去的卡">
      <div v-for="r in rows" :key="r.key" role="listitem">
        <div :class="{ 'trail__text--folded': long(r) && !open[r.key] }">
          <div class="trail__title">{{ r.title }}</div>
          <div v-for="(line, i) in r.lines" :key="i">{{ line }}</div>
        </div>
        <button v-if="long(r)" type="button" class="trail__more" :aria-expanded="!!open[r.key]" @click="open[r.key] = !open[r.key]">{{ open[r.key] ? L.collapse : L.expand }}</button>
      </div>
    </div>`,
};
