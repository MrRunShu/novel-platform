import { computed, reactive, ref, watch } from "vue";
import { Glyph, SearchBox, Segmented, isKept } from "../ui/index.js";
import { COMMON } from "../labels/base.js";
import SeedForm from "./SeedForm.js";
import SeedLineFilter from "./SeedLineFilter.js";
import SeedRow from "./SeedRow.js";
import { SEED } from "./labels.js";
import { NO_LINE, seedGroups } from "./model.js";
import { useReveal } from "./reveal.js";

// 全部伏笔：一条一行，按「埋在哪张故事卡的章里」分组，组能折起。同时只展开一行、只开一个填写框。
export default {
  components: { Glyph, SearchBox, SeedForm, SeedLineFilter, SeedRow, Segmented },
  props: {
    seeds: { type: Array, required: true },
    lines: { type: Array, required: true },
    cards: { type: Array, required: true },
    progress: { type: Object, required: true },
    flashId: { type: String, default: "" },
    perform: { type: Function, required: true },
  },
  emits: ["line", "chapter"], // 线的 id；章的 id
  setup(props) {
    const box = ref(null);
    const filter = reactive({ query: "", status: "all", lineId: null });
    const folded = reactive(new Set());
    const opened = ref("");
    const keepOf = (id) => (id === "new" ? "new:seed/form" : `seed:${id}/form`);
    const editing = ref(["new", ...props.seeds.map((s) => s.id)].find((id) => isKept(keepOf(id))) || ""); // 正在改的伏笔的 id，"new" 是新建；改到一半切走，回来还开着
    const result = computed(() => seedGroups(props.seeds, props.cards, filter));
    const statuses = computed(() => ["all", "open", "closed"].map((value) => ({ value, label: `${SEED[value]} ${result.value.counts[value]}` })));
    const keyOf = (g) => g.card?.id || "";
    const searching = computed(() => !!filter.query.trim());
    const allFolded = computed(() => result.value.groups.every((g) => folded.has(keyOf(g))));
    const emptyText = computed(() => {
      if (searching.value) return COMMON.noMatch;
      return { all: SEED.empty, open: SEED.emptyOpen, closed: SEED.emptyClosed }[filter.status];
    });
    const lineOf = (seed) => props.lines.find((l) => l.id === seed.line_id) || null;
    const toggleGroup = (g) => (folded.has(keyOf(g)) ? folded.delete(keyOf(g)) : folded.add(keyOf(g)));
    const toggleAll = () => (allFolded.value ? folded.clear() : result.value.groups.forEach((g) => folded.add(keyOf(g))));
    const edit = (id) => {
      editing.value = id;
      opened.value = "";
    };
    const save = async (draft) => {
      await props.perform(editing.value === "new" ? { type: "seed-create", ...draft } : { type: "seed-edit", id: editing.value, ...draft });
      editing.value = "";
    };
    watch(() => [filter.query, filter.status, filter.lineId], () => (opened.value = ""));
    // 点名要看的那条可能被筛掉或折起了：先放出来
    useReveal(box, () => props.flashId, (id) => {
      if (!props.seeds.some((s) => s.id === id)) return;
      const visible = () => result.value.groups.find((g) => g.seeds.some((s) => s.id === id));
      if (!visible()) Object.assign(filter, { query: "", status: "all", lineId: null });
      folded.delete(keyOf(visible()));
    });
    return { box, filter, folded, opened, editing, result, statuses, searching, allFolded, emptyText, keyOf, lineOf, toggleGroup, toggleAll, edit, save, keepOf, NO_LINE, SEED };
  },
  template: `
    <div class="lp-tool">
      <SearchBox v-model="filter.query" :label="SEED.search" />
      <Segmented v-model="filter.status" :options="statuses" :label="SEED.status" />
      <SeedLineFilter v-model="filter.lineId" :lines="lines" :seeds="seeds" />
      <span class="ui-sp"></span>
      <button type="button" class="ui-lk" :disabled="editing === 'new'" @click="edit('new')">{{ SEED.add }}</button>
    </div>
    <div class="lp-key"><span><i class="lp-half"></i>{{ SEED.planted }}</span><span><i class="lp-half lp-half--r"></i>{{ SEED.recovered }}</span>
      <span><span class="lp-ripple" aria-hidden="true"><i></i><i></i><i></i></span>{{ SEED.open }}</span>
      <span class="ui-sp"></span><span class="lp-key__note">{{ SEED.colors }}</span>
      <button v-if="result.groups.length > 1 && !searching" type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="toggleAll">{{ allFolded ? SEED.unfoldAll : SEED.foldAll }}</button></div>
    <div ref="box" class="lp-scroll" data-scroll="list" :aria-label="SEED.line">
      <SeedForm v-if="editing === 'new'" :keep="keepOf('new')" :title="SEED.formNew" :seed="{ text: '', line_id: filter.lineId === NO_LINE ? null : filter.lineId }"
                :lines="lines" :progress="progress" :save="save" @cancel="editing = ''" />
      <section v-for="g in result.groups" :key="keyOf(g)" class="lp-group">
        <button type="button" class="lp-group__head" :aria-expanded="!folded.has(keyOf(g)) || searching" @click="toggleGroup(g)">
          <span class="lp-group__turn" :class="{ 'lp-group__turn--shut': folded.has(keyOf(g)) && !searching }"><Glyph name="down" /></span>
          <b class="ui-one">{{ g.card ? g.card.name || g.card.premise : SEED.noCard }}</b><span class="ui-pm">{{ SEED.group(g.seeds.length, g.open) }}</span></button>
        <template v-if="!folded.has(keyOf(g)) || searching">
          <template v-for="s in g.seeds" :key="s.id">
            <SeedForm v-if="editing === s.id" class="lp-inline--solid" :keep="keepOf(s.id)" :title="SEED.formEdit" :seed="s" :lines="lines" :progress="progress" :save="save" @cancel="editing = ''" />
            <SeedRow v-else :seed="s" :line="lineOf(s)" :last="progress.last" :open="opened === s.id" :class="{ 'lp-flash': s.id === flashId }" :data-row="s.id" :perform="perform"
                     @toggle="opened = opened === s.id ? '' : s.id" @edit="edit(s.id)" @line="$emit('line', $event)" @chapter="$emit('chapter', $event)" />
          </template>
        </template>
      </section>
      <div v-if="!result.groups.length && editing !== 'new'" class="lp-none">{{ emptyText }}</div>
    </div>`,
};
