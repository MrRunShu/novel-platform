import { computed, ref } from "vue";
import { SearchBox, refOf } from "../ui/index.js";
import { SMALL_OVER, densityOf } from "./book.js";
import { useWorld } from "./context.js";
import DraftForm from "./DraftForm.js";
import EntryCard from "./EntryCard.js";
import { LIST, PAGE } from "./labels.js";

// 一类条目：格子、搜索、空的样子、备用。派系那一类不用它（FactionList）。
export default {
  components: { DraftForm, EntryCard, SearchBox },
  props: {
    kind: { type: Object, required: true },
    form: { type: Object, default: null }, // 正在新建：newForms.js 给的那张填写卡
    saveForm: { type: Function, required: true },
    freshRef: { type: String, default: "" },
  },
  emits: ["open", "add", "cancel"],
  setup(props) {
    const { book, readonly } = useWorld();
    const query = ref("");
    const entries = computed(() => book.value.entriesOf(props.kind.id));
    const many = computed(() => entries.value.length > SMALL_OVER);
    const rows = computed(() => {
      const q = many.value ? query.value.trim() : "";
      return entries.value.map((entry, index) => ({ entry, index })).filter(({ entry }) => !q || entry.name.includes(q) || book.value.plain(entry.one).includes(q));
    });
    const density = computed(() => densityOf(entries.value.length, !!props.form));
    const emptyText = computed(() => [props.kind.lead, !readonly.value && !book.value.world.blueprint.main ? LIST.emptyHint : ""].filter(Boolean));
    return { query, entries, many, rows, density, emptyText, readonly, refOf, LIST, PAGE };
  },
  template: `
    <div v-if="many" class="wp-bar"><SearchBox v-model="query" :label="LIST.search" small /><span class="ui-sp"></span><span class="ui-pm">{{ LIST.shown(rows.length, entries.length) }}</span></div>
    <div v-if="entries.length" class="wp-grid" :class="['wp-' + kind.look, density && 'wp-' + density]">
      <EntryCard v-for="r in rows" :key="r.entry.id" :entry="r.entry" :kind="kind" :index="r.index" :fresh="refOf('entry', r.entry.id) === freshRef"
                 @open="$emit('open', refOf('entry', r.entry.id), $event)" />
    </div>
    <div v-if="many && !rows.length" class="wp-hint">{{ PAGE.noMatch }}</div>
    <DraftForm v-if="form" :spec="form" :save="saveForm" @cancel="$emit('cancel')" />
    <button v-else-if="entries.length && !readonly" type="button" class="wp-addt" @click="$emit('add')">{{ LIST.addEntry }}</button>
    <div v-else-if="!entries.length" class="wp-empty">
      <b>{{ LIST.empty(kind.name) }}</b><span v-for="t in emptyText" :key="t">{{ t }}</span>
      <button v-if="!readonly" type="button" class="ui-b1" @click="$emit('add')">{{ LIST.addEntry }}</button></div>`,
};
