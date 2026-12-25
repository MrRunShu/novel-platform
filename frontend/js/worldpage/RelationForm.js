import { computed, ref } from "vue";
import { FormActs, SearchBox, useForm } from "../ui/index.js";
import { useWorld } from "./context.js";
import { PAGE, RELATION } from "./labels.js";

const FOUND = 6;

// 新建一条关系：和谁、现在是什么关系，都必填。只记这个人这一边的看法。
export default {
  components: { FormActs, SearchBox },
  props: { person: { type: Object, required: true } },
  emits: ["made", "cancel"],
  setup(props, { emit }) {
    const { book, actions } = useWorld();
    const { id } = props.person;
    const { draft, form, save, cancel } = useForm(() => `person:${id}/relation`, () => ({ to: null, now: "" }), emit);
    const query = ref("");
    const found = computed(() => {
      const known = new Set(props.person.relations.map((r) => r.to));
      const q = query.value.trim();
      return book.value.world.people.filter((p) => p.id !== id && !known.has(p.id) && (!q || p.name.includes(q))).slice(0, FOUND);
    });
    const missing = computed(() => PAGE.missing(!form.value.to && RELATION.who, !form.value.now.trim() && RELATION.now));
    async function submit() {
      if (missing.value) return;
      const made = await save(({ to, now }) => actions.createRelation({ person_id: id, to, now: now.trim() }));
      if (made) emit("made", made.id);
    }
    return { draft, form, query, found, missing, submit, cancel, book, PAGE, RELATION };
  },
  template: `
    <form class="wp-rh" @submit.prevent="submit">
      <div class="fm-f"><span class="fm-lb">{{ RELATION.who }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
        <SearchBox v-model="query" :label="RELATION.searchPerson" small />
        <div class="wp-rnl" role="radiogroup" :aria-label="RELATION.who">
          <button v-for="p in found" :key="p.id" type="button" class="wp-pko" :class="{ 'wp-hi': form.to === p.id }" role="radio" :aria-checked="form.to === p.id" @click="form.to = p.id">
            <span class="wp-ref wp-still"><span class="wp-c1">{{ book.homeName(p) }}</span><span class="wp-c2">{{ p.name }}</span></span></button>
          <span v-if="!found.length" class="wp-hint">{{ RELATION.noPerson }}</span></div></div>
      <label class="fm-f"><span class="fm-lb">{{ RELATION.now }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
        <input v-model="form.now" type="text" class="ui-in ui-in--s" :placeholder="RELATION.nowPlaceholder" :disabled="draft.busy"></label>
      <div class="wp-hint">{{ RELATION.oneSide }}</div>
      <FormActs :submit="PAGE.create" :busy-text="PAGE.creating" :busy="draft.busy" :error="draft.error" :need="missing" @cancel="cancel" />
    </form>`,
};
