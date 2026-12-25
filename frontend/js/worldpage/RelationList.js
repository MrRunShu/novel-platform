import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SearchBox, refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import { PERSON, RELATION } from "./labels.js";
import RefChip from "./RefChip.js";

const SEARCH_OVER = 8;

// 这个人对别人的关系，一条一格，最近变过的排前面。点人名去他的卡，点那句话看它怎么变的。
// 只列出来，不画图、不分变近变远。
export default {
  components: { RefChip, SearchBox },
  props: { person: { type: Object, required: true }, limit: { type: Number, required: true } },
  setup(props) {
    const { book, readonly, openChanges } = useWorld();
    const query = ref("");
    const all = ref(false);
    const rows = computed(() => {
      const q = query.value.trim();
      return [...props.person.relations]
        .sort((a, b) => (b.last_chapter || 0) - (a.last_chapter || 0))
        .map((r) => ({ ...r, ref: refOf("person", r.to), name: book.value.nameOf(refOf("person", r.to), r.to_name) }))
        .filter((r) => !q || r.name.includes(q) || r.now.includes(q));
    });
    const shown = computed(() => (all.value || query.value.trim() ? rows.value : rows.value.slice(0, props.limit)));
    return { query, all, rows, shown, readonly, openChanges, PERSON, RELATION, SEARCH_OVER, COMMON };
  },
  template: `
    <div class="wp-relbox">
      <div class="wp-bh"><slot /><span>{{ RELATION.sum(person.relations.length) }}</span><span class="ui-sp"></span>
        <SearchBox v-if="person.relations.length > SEARCH_OVER" v-model="query" :label="RELATION.search" small />
        <button v-if="!readonly" type="button" class="ui-lk ui-lk--s" @click="openChanges('new:relation')">{{ RELATION.add }}</button></div>
      <div class="wp-rels"><div v-for="r in shown" :key="r.id" class="wp-relrow"><RefChip :ref-id="r.ref" :name="r.name" :tip="RELATION.openPerson(r.name)" />
        <button type="button" class="wp-relb" :data-track="'relation:' + r.id" :title="RELATION.openTip" @click="openChanges('relation:' + r.id)">
          <span class="wp-w">{{ r.now }}</span><span class="wp-rd" :class="{ 'wp-up': r.changes }">{{ r.changes ? RELATION.changed(r.changes, r.last_chapter) : RELATION.still }}</span></button></div></div>
      <button v-if="rows.length > limit && !query.trim()" type="button" class="ui-lk ui-lk--s ui-lk--gray wp-more" @click="all = !all">{{ all ? COMMON.fold : PERSON.more(rows.length - limit, '条') + ' ▸' }}</button>
    </div>`,
};
