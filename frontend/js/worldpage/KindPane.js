import { computed, ref } from "vue";
import { FormActs, isKept, refOf, useDraft } from "../ui/index.js";
import { useWorld } from "./context.js";
import EntryGrid from "./EntryGrid.js";
import FactionList from "./FactionList.js";
import { ASK, LIST, NAV, PAGE } from "./labels.js";
import { FREE, draftKey, newForm } from "./newForms.js";
import SpareRow from "./SpareRow.js";

// 目录里选中一类时右边那一块：标题行（全部确认、改名、删除、新建）、一句说明、条目格子或者派系、备用。
// 换一类要换 key。新建到一半去看别的，回来时填写卡还开着。
export default {
  components: { EntryGrid, FactionList, FormActs, SpareRow },
  props: { kind: { type: Object, required: true }, factionsOpen: { type: Object, required: true }, freshRef: { type: String, default: "" } },
  emits: ["open"],
  setup(props) {
    const { book, readonly, actions, askRemove, attempt, decide, busyRef, flash } = useWorld();
    const { kind } = props;
    const isFactions = kind.builtin === "factions";
    const title = computed(() => (kind.builtin === "rules" ? NAV.rules : props.kind.name));
    const entries = computed(() => book.value.entriesOf(kind.id));
    const spare = computed(() => (readonly.value ? [] : book.value.spareOf(kind.id)));
    const people = computed(() => (isFactions ? book.value.world.people : []));
    const pending = computed(() => {
      if (readonly.value) return [];
      const waiting = (list, type) => list.filter((x) => x.pending).map((x) => refOf(type, x.id));
      return [...waiting(entries.value, "entry"), ...waiting(people.value, "person")];
    });
    const meta = computed(() => LIST.meta(entries.value.length, isFactions ? people.value.length : null, pending.value.length));

    // ---- 新建 ----
    const type = isFactions ? "faction" : "entry";
    const about = { type, home: isFactions ? "" : kind.id };
    const lastPerson = isFactions && [FREE, ...entries.value.map((e) => e.id)].find((home) => isKept(draftKey("person", home)));
    const adding = ref(null); // 正在新建：{ type, home（人物放进哪个派系）}
    if (!readonly.value && isKept(draftKey(type, about.home))) adding.value = about;
    else if (!readonly.value && lastPerson) adding.value = { type: "person", home: lastPerson };
    const spec = computed(() => adding.value && newForm(adding.value.type, { book: book.value, kind, home: adding.value.home }));
    function add(what = about) {
      adding.value = what;
      if (what.type === "person") props.factionsOpen.add(what.home);
    }
    async function save(draft) {
      const { action, body, type: made } = spec.value;
      const { id } = await actions[action](body(draft));
      adding.value = null;
      const box = made === "person" ? draft.home || FREE : id; // 落在哪一匣：人物是他的派系，派系是它自己
      if (isFactions) props.factionsOpen.add(box);
      flash(made === "person" ? `${refOf("person", id)}@${box}` : refOf("entry", id), draft.name);
    }

    // ---- 改名、删除这一类 ----
    const { draft: renaming, open: rename, save: store, drop } = useDraft(() => `kind:${kind.id}/name`, () => ({ name: props.kind.name, lead: props.kind.lead }));
    const problem = computed(() => {
      const name = renaming.value?.now.name.trim();
      if (!name) return PAGE.missing(LIST.kindName);
      return book.value.world.kinds.some((k) => k.id !== kind.id && k.name === name) ? PAGE.duplicate : "";
    });
    const saveName = () => store(({ name, lead }) => actions.saveKind(kind.id, { name: name.trim(), lead: lead.trim() || props.kind.lead }));
    // 空的种类直接删；里面有东西（备用的也算）先确认
    function remove() {
      const n = entries.value.length + spare.value.length;
      const work = () => actions.removeKind(kind.id);
      if (!n) return attempt("kind", work);
      return askRemove({ title: ASK.kind.title(props.kind.name), gone: ASK.kind.gone(n), kept: ASK.kind.kept }, refOf("kind", kind.id), work, LIST.removeKind);
    }
    const sort = () => attempt("kind", () => actions.sortByTime(kind.id));
    const toggle = (key) => (props.factionsOpen.has(key) ? props.factionsOpen.delete(key) : props.factionsOpen.add(key));
    return { title, entries, spare, pending, meta, isFactions, about, adding, spec, add, save, renaming, rename, saveName, drop, problem, remove, sort, toggle, readonly, decide, busyRef, LIST, PAGE };
  },
  template: `
    <div class="wp-ph">
      <span class="wp-title ui-one" :title="title">{{ title }}</span><span class="ui-pm">{{ meta }}</span><span class="ui-sp"></span>
      <button v-if="pending.length" type="button" class="ui-lk wp-gold" :disabled="busyRef" @click="decide('accept', pending)">{{ LIST.confirmAll(pending.length) }}</button>
      <template v-if="!readonly">
        <template v-if="!kind.builtin">
          <button type="button" class="ui-lk ui-lk--gray" @click="rename()">{{ PAGE.rename }}</button>
          <button type="button" class="ui-lk ui-lk--gray" :disabled="busyRef" @click="remove">{{ LIST.removeKind }}</button></template>
        <button v-if="kind.out_of_order" type="button" class="ui-lk" :disabled="busyRef" :title="LIST.sortTip" @click="sort">{{ LIST.sortByTime }}</button>
        <button type="button" class="ui-lk" @click="add()">{{ isFactions ? LIST.addFaction : LIST.addEntry }}</button>
      </template>
    </div>
    <form v-if="renaming" class="wp-bar wp-rename" @submit.prevent="saveName" @keydown.esc="drop">
      <input v-model="renaming.now.name" type="text" class="ui-in ui-in--s wp-q" :aria-label="LIST.kindName" :disabled="renaming.busy" maxlength="20">
      <input v-model="renaming.now.lead" type="text" class="ui-in ui-in--s" :aria-label="LIST.kindLead" :placeholder="LIST.kindLead" :disabled="renaming.busy">
      <FormActs small :busy="renaming.busy" :error="renaming.error" :need="problem" @cancel="drop" />
    </form>
    <div class="wp-about">{{ kind.builtin ? kind.lead : LIST.leadOwn(kind.lead) }}</div>
    <div class="wp-lb" data-scroll>
      <FactionList v-if="isFactions" :opened="factionsOpen" :form="spec" :home="adding ? adding.home : ''" :save-form="save"
                   @toggle="toggle" @open="(...at) => $emit('open', ...at)" @add-person="add({ type: 'person', home: $event })" @cancel="adding = null" />
      <EntryGrid v-else :kind="kind" :form="spec" :save-form="save" :fresh-ref="freshRef" @open="(...at) => $emit('open', ...at)" @add="add()" @cancel="adding = null" />
      <SpareRow v-if="spare.length" :entries="spare" />
    </div>`,
};
