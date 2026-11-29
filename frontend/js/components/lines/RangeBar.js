import { computed, nextTick, onMounted, ref, watch } from "vue";
import { errorText } from "../../api.js";
import { LABELS } from "../../labels.js";
import { duplicateOf, MARK_MAX, MARK_MIN, sizeProblem } from "../../lines/markSegments.js";
import { uiScale } from "../../uiScale.js";

const QUOTE_MAX = 60; // 只给人认出选的是哪一段，太长截断

// 章页"改范围"时，用鼠标选好新范围后贴在选区旁的小条：显示选中的字，"改成这一段"提交，"取消"放弃。
// span 是 {start, end, text, anchor}（见 lines/selectedSpan.js）；mark 是正在改的那条标记；marks 是这一章已有的标记；
// submit(start, end) 由上层真正发请求，失败时原因显示在这里，选中的字不丢。
export default {
  props: {
    span: { type: Object, required: true },
    mark: { type: Object, required: true },
    marks: { type: Array, required: true },
    submit: { type: Function, required: true }, // (起点, 终点) => Promise
  },
  emits: ["cancel"],
  setup(props) {
    const L = LABELS.marks;
    const root = ref(null);
    const style = ref({ left: "8px", top: "8px" });
    const busy = ref(false);
    const error = ref("");

    const quote = computed(() => {
      const chars = Array.from(props.span.text);
      return chars.length > QUOTE_MAX ? chars.slice(0, QUOTE_MAX).join("") + "…" : props.span.text;
    });
    // 正在改的这条记录自己的范围不算"重复"：新范围多半和它自己重合
    const problem = computed(() => {
      const size = sizeProblem(props.span.text);
      if (size) return size.code === "short" ? L.pick.short(size.n, MARK_MIN) : L.pick.long(size.n, MARK_MAX);
      const others = props.marks.filter((m) => m.record_id !== props.mark.record_id);
      const same = duplicateOf(props.span, others, props.mark.line_id, props.mark.kind);
      return same ? L.pick.duplicate(same.line_name, same.kind) : "";
    });
    const ready = computed(() => !problem.value && !busy.value);

    // 贴在选区下面；放不下就放上面。left / top 在缩放后的 CSS 像素里，屏幕坐标要先除以缩放（同 MarkPicker、ContextMenu）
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
    onMounted(place);
    watch([error, problem], place);

    async function onSubmit() {
      if (!ready.value) return;
      busy.value = true;
      error.value = "";
      try {
        await props.submit(props.span.start, props.span.end);
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { L, root, style, busy, error, quote, problem, ready, onSubmit };
  },
  template: `
    <div ref="root" class="rngbar" role="dialog" :aria-label="L.hint" :style="style">
      <p class="rngbar__quote">「{{ quote }}」</p>
      <p v-if="problem" class="rngbar__problem" role="status">{{ problem }}</p>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div class="rngbar__foot">
        <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('cancel')">{{ L.cancel }}</button>
        <button type="button" class="soft-btn soft-btn--deep" :disabled="!ready" @click="onSubmit">{{ L.rangeOk }}</button>
      </div>
    </div>`,
};
