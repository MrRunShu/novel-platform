import { computed, nextTick, onMounted, ref, watch } from "vue";
import LineTags from "./LineTags.js";
import NodeMarks, { cleanPlants, closesForApi, marksReady } from "./NodeMarks.js";
import { errorText } from "../../api.js";
import { LABELS } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";
import { duplicateOf, MARK_MAX, MARK_MIN, sizeProblem } from "../../lines/markSegments.js";
import { uiScale } from "../../uiScale.js";

const QUOTE_MAX = 120; // 引用只给人认出是哪一段，太长截断；CSS 另限三行
const NOTE_MAX = 500; // 和后端 storage/lines.py NOTE_MAX 一致

// 章页里选中文字后弹出的"把这段标成线"：选一条已有的线、写一句说明，两个可选项「埋下了什么」「收了什么」（NodeMarks），点"标上"。
// 它只管表单：线的列表自己用 loadLines 取（每次打开都是最新的），"标上"调 submit（上层真正发请求）；失败时原因显示在这里，输入不丢。
// span 是 {start, end, text, anchor}（见 lines/selectedSpan.js）；marks 是这一章已有的标记，用来拦重复标。
export default {
  components: { LineTags, NodeMarks },
  props: {
    span: { type: Object, required: true },
    marks: { type: Array, required: true },
    loadLines: { type: Function, required: true }, // () => Promise<线数组>
    loadSeeds: { type: Function, default: null }, // () => Promise<没收的伏笔>：「收了什么」选一笔伏笔时用，没给就只能不收或收线
    submit: { type: Function, required: true }, // ({line_id, note, plants: [文字], closes: null | CLOSE_LINE | 伏笔 id}) => Promise
  },
  emits: ["cancel"],
  setup(props) {
    const L = LABELS.marks.pick;
    const root = ref(null);
    const style = ref({ left: "8px", top: "8px", visibility: "hidden" });
    const lines = ref(null); // null：还在读
    const loadError = ref("");
    const lineId = ref("");
    const note = ref("");
    const marks = ref({ plants: [], closes: null });
    const busy = ref(false);
    const error = ref("");

    const quote = computed(() => {
      const chars = Array.from(props.span.text);
      return chars.length > QUOTE_MAX ? chars.slice(0, QUOTE_MAX).join("") + "…" : props.span.text;
    });
    const options = computed(() => (lines.value ?? []).filter((l) => l.state === "").map((l) => ({ id: l.id, name: l.name, vars: lineVars(l.serial), line: l })));
    const problem = computed(() => {
      const size = sizeProblem(props.span.text);
      if (size) return size.code === "short" ? L.short(size.n, MARK_MIN) : L.long(size.n, MARK_MAX);
      const same = lineId.value && duplicateOf(props.span, props.marks, lineId.value);
      return same ? L.duplicate(same.line_name) : "";
    });
    const ready = computed(() => !!lineId.value && !problem.value && !busy.value && marksReady(marks.value));

    // 贴在选区下面；放不下就放上面。left / top 在缩放后的 CSS 像素里，屏幕坐标要先除以缩放（同 ContextMenu）
    async function place() {
      await nextTick();
      if (!root.value) return;
      const scale = uiScale();
      const { anchor } = props.span;
      const width = root.value.offsetWidth;
      const height = root.value.offsetHeight;
      const viewW = window.innerWidth / scale;
      const viewH = window.innerHeight / scale;
      const left = Math.max(8, Math.min(anchor.left / scale, viewW - width - 8));
      const below = anchor.bottom / scale + 8;
      const above = anchor.top / scale - height - 8;
      const top = below + height <= viewH - 8 ? below : above >= 8 ? above : Math.max(8, viewH - height - 8);
      style.value = { left: left + "px", top: top + "px" };
    }
    onMounted(async () => {
      place();
      try {
        lines.value = await props.loadLines();
      } catch (e) {
        lines.value = [];
        loadError.value = errorText(e);
      }
    });
    watch([lines, error, problem, () => marks.value.plants.length, () => marks.value.closes], place);

    async function onSubmit() {
      if (!ready.value) return;
      busy.value = true;
      error.value = "";
      try {
        const { plants, closes } = marks.value;
        await props.submit({
          line_id: lineId.value,
          note: note.value.trim(),
          plants: cleanPlants(plants).map((p) => p.what),
          closes: closesForApi(closes),
        });
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { L, cancel: LABELS.marks.cancel, root, style, lines, loadError, lineId, note, marks, busy, error, quote, options, problem, ready, onSubmit, NOTE_MAX };
  },
  template: `
    <form ref="root" class="mkpick" role="dialog" :aria-label="L.title" :style="style" @submit.prevent="onSubmit">
      <h3 class="mkpick__title">{{ L.title }}</h3>
      <p class="mkpick__quote">「{{ quote }}」</p>
      <div class="mkpick__group">
        <span class="mkpick__label">{{ L.line }}</span>
        <p v-if="lines === null" class="mkpick__hint">{{ L.loading }}</p>
        <p v-else-if="loadError" class="form-error" role="alert">{{ loadError }}</p>
        <p v-else-if="!options.length" class="mkpick__hint">{{ L.noLines }}</p>
        <div v-else class="mkpick__opts" role="radiogroup" :aria-label="L.line">
          <button v-for="o in options" :key="o.id" type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': lineId === o.id }" :aria-checked="lineId === o.id" :style="o.vars" :title="o.name" @click="lineId = o.id">
            <span class="mkpick__dot" aria-hidden="true"></span><span class="mkpick__name">{{ o.name }}</span><LineTags :line="o.line" />
          </button>
        </div>
      </div>
      <input v-model="note" class="pk__in" type="text" :placeholder="L.note" :aria-label="L.note" :maxlength="NOTE_MAX">
      <NodeMarks v-model="marks" :load-seeds="loadSeeds" />
      <p v-if="problem" class="mkpick__problem" role="status">{{ problem }}</p>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div class="mkpick__foot">
        <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('cancel')">{{ cancel }}</button>
        <button type="submit" class="soft-btn soft-btn--deep" :disabled="!ready">{{ L.ok }}</button>
      </div>
    </form>`,
};
