import { computed, onMounted, reactive, ref, watch } from "vue";
import { refOf, useDraft } from "../ui/index.js";
import { hasManyThings, tierLabel } from "./book.js";
import { changeTotal, proposalTotal } from "./changes.js";
import { useWorld } from "./context.js";
import { ASK, PAGE, PERSON, SHEET } from "./labels.js";
import LaterBox from "./LaterBox.js";
import NoteBox from "./NoteBox.js";
import PersonEdit, { personForm } from "./PersonEdit.js";
import PersonPlain from "./PersonPlain.js";
import PersonRich from "./PersonRich.js";
import Pips from "./Pips.js";
import SheetActs from "./SheetActs.js";

// 人物大卡：占满右边。顶上一排是同一个派系的人；内容多了自动换成分标签的版。
export default {
  components: { LaterBox, NoteBox, PersonEdit, PersonPlain, PersonRich, Pips, SheetActs },
  props: {
    person: { type: Object, required: true },
    factionId: { type: [String, Number], default: "" }, // 从哪个派系点进来的；顶上列这个派系的人
    back: { type: String, default: "" }, // 从谁的卡跳过来的（引用）
  },
  emits: ["close", "go", "back", "history", "line", "lines", "removed"],
  setup(props, { emit, expose }) {
    const { book, readonly, actions, askRemove, attempt, busyRef } = useWorld();
    const card = ref(null);
    const self = computed(() => refOf("person", props.person.id));
    const edit = reactive(useDraft(() => self.value + "/edit", () => personForm(props.person)));
    // 点进来的派系里已经没有他了（归属改了）就退回他的主要归属
    const mates = computed(() => {
      const here = book.value.membersOf(props.factionId).all;
      return here.some((p) => p.id === props.person.id) ? here : book.value.membersOf(book.value.entryOf(props.person.main_affiliation)?.id).all;
    });
    const at = computed(() => mates.value.findIndex((p) => p.id === props.person.id));
    const faction = computed(() => book.value.entryOf(props.factionId)?.name || book.value.homeName(props.person));
    const backName = computed(() => (props.back && props.back !== self.value ? book.value.resolve(props.back) : null));
    const rich = computed(() => hasManyThings(props.person));
    const pending = computed(() => props.person.pending && !readonly.value);
    const chapter = computed(() => book.value.world.last_chapter);
    const history = computed(() => {
      const proposed = proposalTotal(props.person);
      const total = changeTotal(props.person);
      return proposed ? PERSON.proposals(proposed) : total ? SHEET.changes(total) : "";
    });
    const step = (d) => mates.value[at.value + d] && emit("go", refOf("person", mates.value[at.value + d].id));
    async function remove() {
      const words = { ...ASK.person, title: ASK.person.title(props.person.name) };
      if (await askRemove(words, self.value, () => actions.removePerson(props.person.id))) emit("removed");
    }
    const fillHero = () => attempt("fill-hero", actions.fillHero);
    // 一个派系几十个人时，顶上那排会比窗口宽：亮着的那张要看得见
    const faces = ref(null);
    const showFace = () => faces.value?.querySelector(".wp-on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    onMounted(showFace);
    watch(() => props.person.id, showFace, { flush: "post" });
    expose({ card });
    return { card, faces, self, edit, mates, at, faction, backName, rich, pending, chapter, history, step, remove, fillHero, busyRef, readonly, refOf, tierLabel, PAGE, PERSON };
  },
  template: `
    <div class="wp-ps">
      <div class="wp-psbar">
        <button type="button" class="ui-lk wp-tofac" :title="PERSON.facTip" @click="$emit('close')"><span class="ui-one">‹ {{ faction }}</span></button>
        <button v-if="backName && !backName.gone" type="button" class="ui-lk wp-backb" :title="PERSON.backTip" @click="$emit('back')">{{ PERSON.backTo(backName.name) }}</button>
        <div ref="faces" class="wp-mates" data-scroll>
          <button v-for="m in mates" :key="m.id" type="button" class="wp-mate" :class="['wp-' + m.tier, { 'wp-on': m.id === person.id }]" :title="m.name + ' · ' + tierLabel(m.tier)"
                  :aria-label="m.name" @click="m.id !== person.id && $emit('go', refOf('person', m.id))">{{ m.name[0] }}</button></div>
        <span class="ui-pm">{{ at + 1 }} / {{ mates.length }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-lk ui-lk--gray" :disabled="at <= 0" @click="step(-1)">{{ PERSON.prev }}</button>
        <button type="button" class="ui-lk ui-lk--gray" :disabled="at >= mates.length - 1" @click="step(1)">{{ PERSON.next }}</button></div>
      <article ref="card" data-land class="wp-pc" :class="['wp-' + person.tier, { 'wp-pend': pending }]" :aria-label="PERSON.label + ' ' + person.name">
        <div class="wp-pch">
          <b>{{ tierLabel(person.tier) }}</b><span v-if="rich && !edit.draft" class="wp-pchname ui-one">{{ person.name }}</span><Pips :tier="person.tier" />
          <span v-if="pending">· {{ person.revised ? PAGE.aiRevised : PAGE.aiPending }}</span><span class="ui-sp"></span>
          <span class="ui-one">{{ chapter ? PERSON.now(chapter) : PERSON.opening }}</span>
          <button v-if="history && !readonly && !edit.draft" type="button" class="ui-lk" :title="PERSON.changesTip" @click="$emit('history')">{{ history }}</button>
          <button type="button" class="ui-lk" @click="$emit('close')">{{ PAGE.putBack }}</button></div>
        <PersonEdit v-if="edit.draft" :key="person.id" :person="person" :edit="edit" />
        <template v-else>
          <component :is="rich ? 'PersonRich' : 'PersonPlain'" :key="person.id" :person="person" @line="$emit('line', $event)" @lines="$emit('lines')">
            <LaterBox v-if="person.later" :text="person.later" person />
            <template #notes><NoteBox ref="note" :target="self" :notes="person.notes" /></template>
          </component>
          <SheetActs v-if="!readonly" :target="self" :pending="pending" :revised="person.revised" @edit="edit.open()" @note="$refs.note.open()" @remove="remove" @removed="$emit('removed')">
            <button v-if="person.to_fill" type="button" class="ui-ai ui-ai--s" :disabled="busyRef" :title="PERSON.fillTip" @click="fillHero">{{ busyRef === 'fill-hero' ? PAGE.busy : PERSON.fill }}</button></SheetActs>
        </template>
      </article>
    </div>`,
};
