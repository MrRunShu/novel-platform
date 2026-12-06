import { computed, nextTick, onMounted, ref, watch } from "vue";
import LineTags from "./LineTags.js";
import { errorText } from "../../api.js";
import { LABELS, LINE_KINDS, LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";
import { duplicateOf, MARK_MAX, MARK_MIN, sizeProblem } from "../../lines/markSegments.js";
import { uiScale } from "../../uiScale.js";

const QUOTE_MAX = 120; // 引用只给人认出是哪一段，太长截断；CSS 另限三行
const NOTE_MAX = 500; // 和后端 storage/lines.py NOTE_MAX 一致

// 章页里选中文字后弹出的"把这段标成线"：选一条已有的线、选种类、写一句说明，点"标上"。
// 它只管表单：线的列表自己用 loadLines 取（每次打开都是最新的），"标上"调 submit（上层真正发请求）；失败时原因显示在这里，输入不丢。
// span 是 {start, end, text, anchor}（见 lines/selectedSpan.js）；marks 是这一章已有的标记，用来拦重复标。
export default {
  components: { LineTags },
  props: {
    span: { type: Object, required: true },
    marks: { type: Array, required: true },
    loadLines: { type: Function, required: true }, // () => Promise<线数组>
    loadSeeds: { type: Function, default: null }, // () => Promise<没收的伏笔>：新建收束时选"收哪一笔"用，没给就只能收线
    submit: { type: Function, required: true }, // ({line_id, kind, note, closes}) => Promise；closes 是选中的那笔伏笔（{id, record_id, what}）或 null（收这条线）
  },
  emits: ["cancel"],
  setup(props) {
    const L = LABELS.marks.pick;
    const root = ref(null);
    const style = ref({ left: "8px", top: "8px", visibility: "hidden" });
    const lines = ref(null); // null：还在读
    const loadError = ref("");
    const lineId = ref("");
    const kind = ref("");
    const note = ref("");
    const busy = ref(false);
    const error = ref("");
    // 收束收什么：收这条线，或收一笔已经埋下的伏笔（点"收一笔伏笔"才去读清单）
    const C = LINES.closes;
    const closeSeed = ref(false);
    const seeds = ref(null); // null：还没读
    const seedKey = ref("");
    const seedError = ref("");
    const keyOf = (x) => x.id ?? `r:${x.record_id}`;
    const seedOptions = computed(() => (seeds.value ?? []).map((x) => ({ key: keyOf(x), item: x, what: x.what, at: C.at(x.chapter_label) })));
    async function chooseCloseSeed(on) {
      closeSeed.value = on;
      if (!on || seeds.value || !props.loadSeeds) return;
      try {
        seeds.value = await props.loadSeeds();
      } catch (e) {
        seeds.value = [];
        seedError.value = errorText(e);
      }
    }
    watch(kind, (k) => k !== "收束" && (closeSeed.value = false));
    const closing = computed(() => kind.value === "收束" && !!props.loadSeeds);

    const quote = computed(() => {
      const chars = Array.from(props.span.text);
      return chars.length > QUOTE_MAX ? chars.slice(0, QUOTE_MAX).join("") + "…" : props.span.text;
    });
    const options = computed(() => (lines.value ?? []).filter((l) => l.state === "").map((l) => ({ id: l.id, name: l.name, vars: lineVars(l.serial), line: l })));
    const problem = computed(() => {
      const size = sizeProblem(props.span.text);
      if (size) return size.code === "short" ? L.short(size.n, MARK_MIN) : L.long(size.n, MARK_MAX);
      const same = lineId.value && kind.value && duplicateOf(props.span, props.marks, lineId.value, kind.value);
      return same ? L.duplicate(same.line_name, same.kind) : "";
    });
    const ready = computed(() => !!lineId.value && !!kind.value && !problem.value && !busy.value && !(closeSeed.value && !seedKey.value));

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
    watch([lines, error, problem], place);

    async function onSubmit() {
      if (!ready.value) return;
      busy.value = true;
      error.value = "";
      try {
        const closes = closeSeed.value ? (seeds.value ?? []).find((x) => keyOf(x) === seedKey.value) : null;
        await props.submit({ line_id: lineId.value, kind: kind.value, note: note.value.trim(), closes: closes ?? null });
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { C, closing, closeSeed, seeds, seedKey, seedError, seedOptions, chooseCloseSeed, L, cancel: LABELS.marks.cancel, root, style, lines, loadError, lineId, kind, note, busy, error, quote, options, problem, ready, onSubmit, LINE_KINDS, NOTE_MAX };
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
      <div class="mkpick__group">
        <span class="mkpick__label">{{ L.kind }}</span>
        <div class="mkpick__opts" role="radiogroup" :aria-label="L.kind">
          <button v-for="k in LINE_KINDS" :key="k.key" type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': kind === k.label }" :aria-checked="kind === k.label" @click="kind = k.label">{{ k.label }}</button>
        </div>
      </div>
      <div v-if="closing" class="mkpick__group">
        <span class="mkpick__label">{{ C.label }}</span>
        <div class="mkpick__opts" role="radiogroup" :aria-label="C.label">
          <button type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': !closeSeed }" :aria-checked="!closeSeed" @click="chooseCloseSeed(false)">{{ C.line }}</button>
          <button type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': closeSeed }" :aria-checked="closeSeed" @click="chooseCloseSeed(true)">{{ C.seed }}</button>
        </div>
        <template v-if="closeSeed">
          <p v-if="seeds === null" class="mkpick__hint">{{ C.loading }}</p>
          <p v-else-if="seedError" class="form-error" role="alert">{{ seedError }}</p>
          <p v-else-if="!seedOptions.length" class="mkpick__hint">{{ C.none }}</p>
          <div v-else class="mkpick__seeds" role="radiogroup" :aria-label="C.pick">
            <button v-for="o in seedOptions" :key="o.key" type="button" role="radio" class="mkpick__seed" :class="{ 'mkpick__seed--on': seedKey === o.key }" :aria-checked="seedKey === o.key" :title="o.what" @click="seedKey = o.key">
              <span class="mkpick__seed-what">{{ o.what }}</span><span class="mkpick__seed-at">{{ o.at }}</span>
            </button>
          </div>
        </template>
      </div>
      <input v-model="note" class="pk__in" type="text" :placeholder="L.note" :aria-label="L.note" :maxlength="NOTE_MAX">
      <p v-if="problem" class="mkpick__problem" role="status">{{ problem }}</p>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div class="mkpick__foot">
        <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('cancel')">{{ cancel }}</button>
        <button type="submit" class="soft-btn soft-btn--deep" :disabled="!ready">{{ L.ok }}</button>
      </div>
    </form>`,
};
