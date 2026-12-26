import { computed, ref } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import { SearchBox, Segmented, SelectMenu, isKept, nextLineColor, useTask } from "../ui/index.js";
import LineForm from "./LineForm.js";
import LineRow from "./LineRow.js";
import { FORM, LIST } from "./labels.js";
import { useReveal } from "./reveal.js";

const NEW_LINE = "new:line/form";

// 全部故事线：工具条、吸顶的表头、待确认的新线、一条线一行。
// filter（v-model）：{ query, closed, oldestFirst }；sections 是按它筛好、排好的线（model.js 的 lineSections）。
export default {
  components: { LineForm, LineRow, SearchBox, Segmented, SelectMenu },
  props: {
    filter: { type: Object, required: true },
    sections: { type: Array, required: true },
    lines: { type: Array, required: true },
    pending: { type: Array, required: true }, // 待确认的，和候选
    cards: { type: Array, required: true },
    flashId: { type: String, default: "" },
    perform: { type: Function, required: true },
  },
  emits: ["update:filter", "open", "created"],
  setup(props, { emit }) {
    const box = ref(null);
    const creating = ref(isKept(NEW_LINE));
    const answering = ref(""); // 正在处理、或者没处理成的那条待确认
    const { busy, error, run } = useTask();
    const set = (patch) => emit("update:filter", { ...props.filter, ...patch });
    const query = computed(() => props.filter.query.trim());
    const closedCount = computed(() => props.lines.filter((l) => l.closed).length);
    const statuses = computed(() => [
      { value: false, label: `${LIST.open} ${props.lines.length - closedCount.value}` },
      { value: true, label: `${LIST.closed} ${closedCount.value}` },
    ]);
    const total = computed(() => props.sections.reduce((n, s) => n + s.lines.length, 0));
    const emptyText = computed(() => (query.value ? COMMON.noMatch : props.filter.closed ? LIST.emptyClosed : LIST.empty));

    async function create(draft) {
      const color = draft.color || nextLineColor(props.lines.map((l) => l.color));
      const made = await props.perform({ type: "line-create", name: draft.name, intro: draft.intro, color });
      creating.value = false;
      if (made?.id) emit("created", made.id);
    }
    const isCandidate = (line) => line.state === "candidate";
    async function answer(line, accept) {
      answering.value = line.id;
      const ok = await run(() => props.perform(isCandidate(line) ? { type: "line-delete", id: line.id } : { type: "line-pending", id: line.id, accept }));
      if (ok && accept) emit("created", line.id);
    }
    const homes = computed(() => props.cards.map((c) => ({ value: `card:${c.id}`, label: c.name })));
    async function use(id, where) {
      answering.value = id;
      if (await run(() => props.perform({ type: "line-use", id, where }))) emit("created", id);
    }
    useReveal(box, () => props.flashId);
    return { box, creating, answering, busy, error, set, query, statuses, total, emptyText, create, isCandidate, answer, homes, use, NEW_LINE, COMMON, FORM, LINE, LIST };
  },
  template: `
    <div class="lp-tool">
      <SearchBox :model-value="filter.query" :label="LIST.search" @update:model-value="set({ query: $event })" />
      <Segmented :model-value="filter.closed" :options="statuses" :label="LIST.status" @update:model-value="set({ closed: $event })" />
      <span class="ui-sp"></span>
      <button type="button" class="ui-lk" :disabled="creating" @click="creating = true">{{ LINE.create }}</button>
    </div>
    <div ref="box" class="lp-scroll" data-scroll="list" :aria-label="LIST.columns.line">
      <div class="lp-cap lp-cols"><span>{{ LIST.columns.line }}</span><span class="lp-cap__trend"><span>{{ LIST.columns.trend }}</span><span>{{ LIST.columns.now }}</span></span>
        <button type="button" class="lp-sort" :title="filter.oldestFirst ? LIST.oldest : LIST.newest" @click="set({ oldestFirst: !filter.oldestFirst })">{{ LIST.recent }} {{ filter.oldestFirst ? '↑' : '↓' }}</button></div>
      <LineForm v-if="creating" class="lp-inline--top" :keep="NEW_LINE" :title="FORM.create" :names="lines.map((l) => l.name)" with-color
                :submit-text="COMMON.create" :busy-text="COMMON.creating" :save="create" @cancel="creating = false" />
      <div v-for="p in query ? [] : pending" :key="p.id" class="lp-pend" :class="{ 'lp-flash': p.id === flashId }" :data-row="p.id">
        <span class="lp-info"><span class="lp-name"><b class="ui-one">{{ p.name }}</b><span class="ui-kd ui-kd--ai">{{ isCandidate(p) ? LIST.candidate : LIST.suggested }}</span></span>
          <span class="lp-intro">{{ p.intro }}</span><span class="lp-pend__why">{{ p.source ? p.source + '。' : '' }}{{ isCandidate(p) ? LIST.candidateNote : LIST.suggestedNote }}</span>
          <span v-if="error && answering === p.id" class="fm-warn" role="alert">{{ error }}</span></span>
        <button type="button" class="ui-b2 lp-pend__no" :disabled="busy" @click="answer(p, false)">{{ isCandidate(p) ? COMMON.remove : COMMON.ignore }}</button>
        <SelectMenu v-if="isCandidate(p)" model-value="" :options="homes" :label="LIST.useIn" :placeholder="LIST.useIn" align-right :disabled="busy || !homes.length" @update:model-value="use(p.id, $event)" />
        <button v-else type="button" class="ui-b1" :disabled="busy" @click="answer(p, true)">{{ busy && answering === p.id ? COMMON.busy : COMMON.adopt }}</button>
      </div>
      <template v-for="s in sections" :key="s.closed">
        <div v-if="query && total" class="lp-sec">{{ LIST.found(s.closed, s.lines.length) }}</div>
        <LineRow v-for="l in s.lines" :key="l.id" :line="l" :class="{ 'lp-flash': l.id === flashId }" :data-row="l.id" @click="$emit('open', l.id)" />
      </template>
      <div v-if="!total && !creating && (query || filter.closed || !pending.length)" class="lp-none">{{ emptyText }}</div>
    </div>`,
};
