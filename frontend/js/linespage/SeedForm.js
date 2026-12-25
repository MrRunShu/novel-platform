import { computed, nextTick, onMounted, ref } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import { FormActs, useForm } from "../ui/index.js";
import { SEED } from "./labels.js";
import { lineVars } from "./lineVars.js";
import { isWritten } from "./layout.js";
import { chapterNumber } from "./model.js";

const PAGE = 8; // 线多于这么多先搜，一次列这么多

// 新建、修改一条伏笔：内容、埋设章节必填，所属故事线可选。save({ text, chapter_no, line_id }) => Promise，失败时字还在、原因写在下面。
// keep：没存的字记在哪，切走再回来还在。
export default {
  components: { FormActs },
  props: {
    keep: { type: String, required: true },
    title: { type: String, required: true },
    seed: { type: Object, required: true },
    lines: { type: Array, required: true },
    progress: { type: Object, required: true },
    save: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const start = () => ({ text: props.seed.text, no: String(props.seed.planted?.no || ""), lineId: props.seed.line_id || null });
    const { draft, form, save, cancel, onKey } = useForm(() => props.keep, start, emit);
    const query = ref("");
    const first = ref(null);
    const no = computed(() => chapterNumber(form.value.no));
    const problem = computed(() => {
      const missing = COMMON.missing(!form.value.text.trim() && SEED.text, !form.value.no.trim() && SEED.plantedNo);
      if (missing) return missing;
      const end = props.seed.closed || props.seed.planned_close;
      if (Number.isNaN(no.value)) return SEED.notNumber;
      if (no.value && !isWritten(props.progress, no.value)) return SEED.notWritten(no.value);
      return end && no.value > end.no ? SEED.tooLate(end.no) : "";
    });
    const many = computed(() => props.lines.length > PAGE);
    // 选中的那条一直留在最前面，搜别的也看得见
    const found = computed(() => props.lines.filter((l) => l.id !== form.value.lineId && l.name.includes(query.value.trim())));
    const choices = computed(() => {
      if (!many.value) return props.lines;
      const own = props.lines.filter((l) => l.id === form.value.lineId);
      return [...own, ...found.value.slice(0, PAGE - own.length)];
    });
    const note = computed(() => {
      const rest = found.value.length - choices.value.filter((l) => l.id !== form.value.lineId).length;
      if (!many.value) return "";
      return !found.value.length ? COMMON.noMatch : rest > 0 ? COMMON.more(rest) : "";
    });
    const submit = () => !problem.value && save(({ text, lineId }) => props.save({ text: text.trim(), chapter_no: no.value, line_id: lineId }));
    onMounted(() => nextTick(() => first.value?.focus()));
    return { draft, form, query, first, problem, many, choices, note, submit, cancel, onKey, lineVars, COMMON, LINE, SEED };
  },
  template: `
    <div class="lp-inline" role="group" :aria-label="title" @keydown="onKey($event, submit)">
      <div class="fm-h lp-inline__title">{{ title }}</div>
      <div class="lp-inline__row">
        <label class="fm-f lp-inline__grow"><span class="fm-lb">{{ SEED.text }}<span class="fm-lb__req">{{ COMMON.required }}</span></span>
          <input ref="first" v-model="form.text" type="text" class="ui-in ui-in--work" :aria-label="SEED.text" :disabled="draft.busy"></label>
        <label class="fm-f"><span class="fm-lb">{{ SEED.plantedNo }}<span class="fm-lb__req">{{ COMMON.required }}</span></span>
          <input v-model="form.no" type="text" inputmode="numeric" class="ui-in lp-num" :aria-label="SEED.plantedNo" :disabled="draft.busy"></label>
      </div>
      <div class="fm-f"><span class="fm-lb">{{ SEED.ofLine }}<span class="fm-lb__opt">{{ COMMON.optional }}</span></span>
        <div class="lp-chips">
          <input v-if="many" v-model="query" type="search" class="ui-in ui-in--s lp-linequery" :placeholder="LINE.search" :aria-label="LINE.search">
          <button type="button" class="lp-chip" :class="{ 'lp-chip--on': !form.lineId }" :aria-pressed="!form.lineId" @click="form.lineId = null"><i class="lp-half lp-half--s"></i>{{ LINE.none }}</button>
          <button v-for="l in choices" :key="l.id" type="button" class="lp-chip" :class="{ 'lp-chip--on': form.lineId === l.id }" :aria-pressed="form.lineId === l.id" :style="lineVars(l)"
                  :title="l.name" @click="form.lineId = l.id"><i class="lp-half lp-half--s"></i><span class="ui-one">{{ l.name }}</span></button>
          <span v-if="note" class="ui-pm">{{ note }}</span>
        </div></div>
      <FormActs :busy="draft.busy" :error="draft.error" :need="problem" @submit="submit" @cancel="cancel" />
    </div>`,
};
