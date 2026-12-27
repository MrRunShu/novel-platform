import { computed, ref } from "vue";
import { COMMON, OUTCOMES, SLOW, STAGE_PACES } from "../labels/base.js";
import { RefPicker, Segmented } from "../ui/index.js";
import { EditText, OpinionBar, SaidLine } from "./IdeaParts.js";
import { canAskTurn, cellOf, finishAnswer, isAddedTurn, refsOf, stageAnswer, turnsOf } from "./ideaEdits.js";
import { IDEA } from "./labels.js";
import { usePanel } from "./panelContext.js";

const CELLS = ["name", "situation", "goal"];

// AI 起草的一张阶段卡：每一格点了就能改，或者写一句意见重来。第二张起先看上一段怎么收的尾。
// 给已经定下的阶段加一个转折点时也是它，只有转折点那一格。
// card.last 是上一个阶段 { name, before }，不知道就没有。draft 见 ideaEdits.js。
export default {
  components: { EditText, OpinionBar, RefPicker, SaidLine, Segmented },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = computed(() => props.card.draft);
    const locked = computed(() => props.busy || !!props.card.busy); // 卡上正干着活时答不了，字还能改
    const added = computed(() => isAddedTurn(idea.value));
    const cell = (key) => cellOf(idea.value, props.draft, key);
    const set = (key, value) => (props.draft.cells[key] = value);
    const slow = computed(() => !added.value && cell("pace") === SLOW);

    const turns = computed(() => turnsOf(idea.value, props.draft));
    const setTurn = (i, text) => set("turns", turns.value.map((t, at) => (at === i ? { ...t, text } : t)));
    const dropTurn = (i) => set("turns", turns.value.filter((_, at) => at !== i));
    const writeTurn = () => set("turns", [...turns.value, { text: "", chapter_id: null }]);

    // ---- 引用内容 ----
    const { refGroups, needRefs } = usePanel();
    const picker = ref(null); // 贴着哪个按钮开；空是关着
    const chosen = computed(() => refsOf(idea.value, props.draft).map((it) => ({ ref: it, name: props.draft.names[it] || idea.value.names[it] || COMMON.unnamed })));
    const drop = (it) => set("refs", refsOf(idea.value, props.draft).filter((x) => x !== it));
    function toggle({ ref: it, name }) {
      if (refsOf(idea.value, props.draft).includes(it)) return drop(it);
      props.draft.names[it] = name;
      set("refs", [...refsOf(idea.value, props.draft), it]);
    }
    function openPicker(e) {
      if (picker.value) return (picker.value = null);
      needRefs();
      picker.value = e.currentTarget;
    }

    function again(key) {
      const text = key === "redo" ? props.draft.opinion.trim() : "";
      props.draft.asked = { key, text };
      emit("answer", { key, text });
    }
    const yes = () => emit("answer", stageAnswer(idea.value, props.draft));
    const finish = () => emit("answer", finishAnswer(idea.value, props.draft));
    const askable = computed(() => added.value || canAskTurn(idea.value));
    return { idea, locked, added, cell, set, slow, turns, setTurn, dropTurn, writeTurn, refGroups, picker, chosen, drop, toggle, openPicker, again, yes, finish, askable, CELLS, COMMON, IDEA, OUTCOMES, STAGE_PACES };
  },
  template: `
    <div class="ch-leaf__body">
      <template v-if="!added && idea.no > 1">
        <div class="ch-say">{{ IDEA.lastDone(card.last?.name) }}</div>
        <div class="ch-ft" :class="{ 'ch-ft--one': !card.last?.before }">
          <div v-if="card.last?.before"><small>{{ IDEA.from }}</small>{{ card.last.before }}</div><span v-if="card.last?.before" aria-hidden="true">→</span>
          <div><small>{{ IDEA.to }}</small><EditText :model-value="cell('last_after')" :label="IDEA.to" :busy="busy" @update:model-value="set('last_after', $event)" /></div></div>
        <div class="ch-fld"><span class="ch-fld__k">{{ IDEA.lastEnding }}</span><EditText :model-value="cell('last_ending')" :label="IDEA.lastEnding" :busy="busy" @update:model-value="set('last_ending', $event)" /></div>
        <div class="ch-say">{{ IDEA.lastOutcome }}</div>
        <div class="ch-ways" role="radiogroup" :aria-label="IDEA.lastOutcome"><button v-for="x in OUTCOMES" :key="x" type="button" role="radio" class="ch-way" :aria-checked="cell('last_outcome') === x" :disabled="busy" @click="set('last_outcome', x)">{{ x }}</button></div>
      </template>
      <div v-if="!added" class="ch-say">{{ IDEA.stageHint }}</div>
      <div class="ch-fld">
        <template v-if="!added">
          <template v-for="key in CELLS" :key="key"><span class="ch-fld__k">{{ IDEA.cells[key] }}</span><EditText :model-value="cell(key)" :label="IDEA.cells[key]" :busy="busy" @update:model-value="set(key, $event)" /></template>
          <span class="ch-fld__k ch-fld__k--seg">{{ IDEA.cells.pace }}</span><div><Segmented :model-value="cell('pace')" :options="STAGE_PACES" :label="IDEA.cells.pace" small @update:model-value="set('pace', $event)" /></div>
          <span class="ch-fld__k">{{ IDEA.cells.ending }}</span><EditText :model-value="cell('ending')" :label="IDEA.cells.ending" :hint="IDEA.endingHint" :busy="busy" @update:model-value="set('ending', $event)" />
          <span class="ch-fld__k ch-fld__k--seg">{{ IDEA.cells.refs }}</span>
          <div><div class="ch-refs"><span v-for="r in chosen" :key="r.ref" class="ch-ref" :title="r.name"><span class="ui-one">{{ r.name }}</span><button type="button" :aria-label="IDEA.dropRef(r.name)" :disabled="busy" @click="drop(r.ref)">×</button></span>
            <button type="button" class="ch-ref ch-ref--add" :aria-expanded="!!picker" :disabled="busy" @click="openPicker">{{ IDEA.addRef }}</button></div>
            <div class="ch-say">{{ chosen.length ? IDEA.refsHint : IDEA.noRefs }}</div></div>
        </template>
        <template v-if="!slow">
          <span class="ch-fld__k">{{ IDEA.cells.turns }}</span>
          <div class="ch-turns">
            <div v-for="(t, i) in turns" :key="i" class="ch-turn"><i class="ui-turnmk" aria-hidden="true"></i><EditText :model-value="t.text" :label="IDEA.cells.turns" :hint="IDEA.turnHint" :busy="busy" @update:model-value="setTurn(i, $event)" />
              <button v-if="!i && askable" type="button" class="ch-rr" :title="IDEA.another" :aria-label="IDEA.another" :disabled="locked" @click="again('turn')">
                <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true"><path d="M15.6 10.4a5.7 5.7 0 1 1-1.7-4.4M14.4 2.8v3.5h-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /></svg></button>
              <button v-if="!added" type="button" class="ch-x" :disabled="busy" @click="dropTurn(i)">{{ COMMON.remove }}</button></div>
            <div v-if="turns.length" class="ch-say">{{ added ? idea.body.why : IDEA.turnNote }}</div>
            <div v-else class="ch-noturn"><span class="ch-say">{{ IDEA.noTurn }}</span>
              <button v-if="askable" type="button" class="ch-x ch-x--go" :disabled="locked" @click="again('turn')">{{ IDEA.askTurn }}</button><button type="button" class="ch-x ch-x--go" :disabled="busy" @click="writeTurn">{{ IDEA.writeTurn }}</button></div>
          </div>
        </template>
      </div>
      <SaidLine :said="idea.said" />
      <OpinionBar v-model="draft.opinion" :hint="IDEA.stageOpinion" :busy="locked" @submit="again('redo')" />
      <RefPicker v-if="picker" :anchor="picker" :groups="refGroups" :chosen="chosen.map((r) => r.ref)" @toggle="toggle" @close="picker = null" />
    </div>
    <div class="ch-acts"><span class="ui-sp"></span>
      <button v-if="idea.can_finish" type="button" class="ui-lk ui-lk--s ui-lk--gray" :title="IDEA.finishTip" :disabled="locked" @click="finish">{{ IDEA.finish }}</button>
      <button v-if="added" type="button" class="ui-b2" :disabled="locked" @click="$emit('answer', { key: 'no' })">{{ IDEA.dropTurn }}</button>
      <button type="button" class="ui-b1" :disabled="locked" @click="yes">{{ busy ? COMMON.busy : added ? IDEA.addTurn : IDEA.settle }}</button></div>`,
};
