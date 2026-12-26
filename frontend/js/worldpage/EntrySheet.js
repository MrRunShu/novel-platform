import { computed, reactive, ref } from "vue";
import { refOf, useDraft } from "../ui/index.js";
import { useWorld } from "./context.js";
import EntryEdit, { entryForm } from "./EntryEdit.js";
import { ASK, PAGE, PERSON, SHEET } from "./labels.js";
import LaterBox from "./LaterBox.js";
import NoteBox from "./NoteBox.js";
import RefChip from "./RefChip.js";
import RefText from "./RefText.js";
import SheetActs from "./SheetActs.js";

// 翻开的一条设定：从格子里拿起来放在中间，两边箭头换上一条、下一条。看和改都在这张卡里。
export default {
  components: { EntryEdit, LaterBox, NoteBox, RefChip, RefText, SheetActs },
  props: { entry: { type: Object, required: true }, historyOpen: Boolean },
  emits: ["close", "go", "history", "removed"],
  setup(props, { emit, expose }) {
    const { book, readonly, decide, busyRef, attempt, actions, askRemove } = useWorld();
    const card = ref(null);
    const self = computed(() => refOf("entry", props.entry.id));
    const edit = reactive(useDraft(() => self.value + "/edit", () => entryForm(props.entry)));
    const kind = computed(() => book.value.kindOf(props.entry.kind_id));
    const siblings = computed(() => book.value.entriesOf(props.entry.kind_id));
    const at = computed(() => siblings.value.findIndex((e) => e.id === props.entry.id));
    const isFaction = computed(() => kind.value.builtin === "factions");
    const isEra = computed(() => kind.value.look === "era" && !readonly.value);
    const members = computed(() => (isFaction.value ? book.value.membersOf(props.entry.id) : null));
    const rules = computed(() => props.entry.rules.filter((r) => !r.pending));
    const waiting = computed(() => (readonly.value ? [] : props.entry.rules.filter((r) => r.pending)));
    const pending = computed(() => props.entry.pending && !readonly.value);
    const step = (d) => siblings.value[at.value + d] && emit("go", refOf("entry", siblings.value[at.value + d].id));
    const move = (d) => attempt(self.value, () => actions.moveEntry(props.entry.id, d));
    const shelve = async () => (await attempt(self.value, () => actions.setSpare(props.entry.id, true))) && emit("removed");
    async function remove() {
      const words = { ...(isFaction.value ? ASK.faction : ASK.entry), title: ASK.entry.title(props.entry.name) };
      if (await askRemove(words, self.value, () => actions.removeEntry(props.entry.id))) emit("removed");
    }
    expose({ card });
    return { card, self, edit, kind, siblings, at, isFaction, isEra, members, rules, waiting, pending, step, move, shelve, remove, readonly, decide, busyRef, refOf, PAGE, PERSON, SHEET };
  },
  template: `
    <div class="wp-stage" :class="{ 'wp-hvs': historyOpen }">
      <button type="button" class="wp-dim" :title="PAGE.putBack" :aria-label="PAGE.putBack" @click="$emit('close')"></button>
      <button type="button" class="wp-arrow" :disabled="at <= 0" :title="SHEET.prev" :aria-label="SHEET.prev" @click="step(-1)">‹</button>
      <article ref="card" data-land class="wp-open" :class="{ 'wp-pend': pending }" :aria-label="entry.name">
        <div class="wp-oh">
          <span class="wp-okind">{{ kind.name }}</span><span v-if="pending">· {{ entry.revised ? PAGE.aiRevised : PAGE.aiPending }}</span><span class="ui-sp"></span>
          <span class="ui-num wp-pos">{{ at + 1 }} / {{ siblings.length }}</span>
          <button v-if="entry.changes && !readonly" type="button" class="ui-lk" :title="SHEET.changesTip" @click="$emit('history')">{{ SHEET.changes(entry.changes) }}</button>
          <button type="button" class="ui-lk" @click="$emit('close')">{{ PAGE.putBack }}</button></div>
        <EntryEdit v-if="edit.draft" :key="entry.id" :entry="entry" :kind="kind" :edit="edit" />
        <template v-else>
          <div class="wp-ob" data-scroll>
            <div class="wp-on2">{{ entry.name }}</div>
            <div v-if="entry.when || isEra" class="wp-ol"><span class="wp-l">{{ SHEET.when }}</span><span class="wp-v">{{ entry.when }}<template v-if="isEra">
              <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="at <= 0 || busyRef" @click="move(-1)">{{ SHEET.up }}</button>
              <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="at >= siblings.length - 1 || busyRef" @click="move(1)">{{ SHEET.down }}</button></template></span></div>
            <div class="wp-otx"><RefText :text="entry.one" /></div>
            <div v-if="rules.length" class="wp-ol"><span class="wp-l">{{ isFaction ? SHEET.factionRules : SHEET.rules }}</span>
              <div><div v-for="r in rules" :key="r.id" class="wp-bl"><span><RefText :text="r.text" /></span></div></div></div>
            <div v-if="waiting.length" class="wp-ol"><span class="wp-l wp-ailabel">{{ SHEET.aiAdded }}</span><div class="wp-notes">
              <div v-for="r in waiting" :key="r.id" class="wp-sugi"><span class="wp-grow"><RefText :text="r.text" /></span>
                <button type="button" class="ui-lk ui-lk--s wp-gold" :disabled="busyRef" @click="decide('accept', ['rule:' + r.id])">{{ PAGE.confirm }}</button>
                <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busyRef" @click="decide('reject', ['rule:' + r.id])">{{ PAGE.ignore }}</button></div></div></div>
            <div v-if="entry.clash" class="wp-sugi wp-clashbox"><span><RefText :text="entry.clash" /><span class="wp-ailabel">{{ SHEET.clashHint }}</span></span></div>
            <div v-if="entry.relations.length" class="wp-ol"><span class="wp-l">{{ SHEET.relations }}</span><div class="wp-chips"><RefChip v-for="r in entry.relations" :key="r" :ref-id="r" /></div></div>
            <div v-if="members && members.all.length" class="wp-ol"><span class="wp-l">{{ SHEET.members }}</span><div class="wp-chips">
              <RefChip v-for="p in members.own" :key="p.id" :ref-id="refOf('person', p.id)" :head="PERSON.home" />
              <RefChip v-for="p in members.guest" :key="p.id" :ref-id="refOf('person', p.id)" :head="PERSON.other" /></div></div>
            <LaterBox v-if="entry.later" :text="entry.later" />
            <NoteBox ref="note" :key="entry.id" :target="self" :notes="entry.notes" />
          </div>
          <SheetActs v-if="!readonly" :target="self" :pending="pending" :revised="entry.revised" @edit="edit.open()" @note="$refs.note.open()" @remove="remove" @removed="$emit('removed')">
            <button type="button" class="ui-lk ui-lk--gray" :disabled="busyRef" :title="SHEET.shelveTip" @click="shelve">{{ SHEET.shelve }}</button></SheetActs>
        </template>
      </article>
      <button type="button" class="wp-arrow" :disabled="at >= siblings.length - 1" :title="SHEET.next" :aria-label="SHEET.next" @click="step(1)">›</button>
    </div>`,
};
