import { computed } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { SayBar, SkillsUsed } from "../ui/index.js";
import { EditText, SaidLine, SmallCheck } from "./IdeaParts.js";
import { OWN, hasChoice, turnAnswer, turnDone, turnRedo } from "./ideaEdits.js";
import { IDEA } from "./labels.js";

// 转折点写之前停下来问：出了什么事、怎么选。两样都能改，也能自己写一种。draft 见 ideaEdits.js。
export default {
  components: { EditText, SaidLine, SayBar, SkillsUsed, SmallCheck },
  directives: { autoGrow },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = computed(() => props.card.draft);
    const body = computed(() => idea.value.body);
    const locked = computed(() => props.busy || !!props.card.busy);
    const what = computed({ get: () => props.draft.what ?? body.value.what, set: (now) => (props.draft.what = now) });
    const pick = (n) => !props.busy && (props.draft.pick = n);
    // 改了哪一种的字，选的就是它
    function write(cell, n, text) {
      props.draft[cell][n] = text;
      props.draft.pick = n;
    }
    function writeOwn(text) {
      props.draft.own = text;
      if (text.trim()) props.draft.pick = OWN;
      else if (props.draft.pick === OWN) props.draft.pick = 0;
    }
    const ready = computed(() => hasChoice(props.draft));
    const yes = () => emit("answer", turnAnswer(idea.value, props.draft));
    function redo() {
      const reply = turnRedo(idea.value, props.draft);
      props.draft.asked = reply;
      emit("answer", reply);
    }
    const ends = computed({ get: () => turnDone(idea.value, props.draft), set: (now) => (props.draft.ends = now) });
    return { idea, body, ends, locked, what, pick, write, writeOwn, ready, yes, redo, OWN, COMMON, IDEA };
  },
  template: `
    <div class="ch-leaf__body">
      <div><EditText v-model="what" :label="IDEA.what" :busy="busy" />
        <div v-for="x in body.names" :key="x.name" class="ch-gls"><b>{{ x.name }}</b>：{{ x.what }}</div></div>
      <div class="ch-say">{{ IDEA.turnPickHint }}</div>
      <div v-for="(o, i) in body.options" :key="i" class="ch-tpo" :class="{ 'ch-tpo--on': draft.pick === i + 1 }" :data-way="i + 1" @click="pick(i + 1)">
        <button type="button" class="ch-tpo__mk" role="radio" :aria-checked="draft.pick === i + 1" :aria-label="draft.texts[i + 1] ?? o.text" :disabled="busy" @click.stop="pick(i + 1)"><i class="ui-turnmk" aria-hidden="true"></i></button>
        <div class="ch-sg__main"><EditText :model-value="draft.texts[i + 1] ?? o.text" :label="IDEA.wayLabel(i + 1)" :busy="busy" @update:model-value="write('texts', i + 1, $event)" />
          <EditText class="ch-edt--sub" :model-value="draft.effects[i + 1] ?? o.effect" :label="IDEA.effectLabel(i + 1)" :busy="busy" @update:model-value="write('effects', i + 1, $event)" /></div></div>
      <textarea v-auto-grow rows="1" class="ch-area" :class="{ 'ch-area--on': draft.pick === OWN }" :value="draft.own" :placeholder="IDEA.ownWay" :aria-label="IDEA.ownWay" :disabled="busy" @focus="draft.own.trim() && pick(OWN)" @input="writeOwn($event.target.value)"></textarea>
      <SmallCheck v-model="ends" :busy="busy">{{ IDEA.endsStage }}</SmallCheck>
      <SaidLine :said="idea.said" />
      <SayBar v-model="draft.opinion" :hint="IDEA.turnOpinion" :label="IDEA.opinion" :submit="IDEA.redo" :busy="locked" @submit="redo" />
    </div>
    <div class="ch-acts"><button type="button" class="ui-lk ui-lk--s ui-lk--gray ch-acts__left" :title="IDEA.noTurningTip" :disabled="locked" @click="$emit('answer', { key: 'no' })">{{ IDEA.noTurning }}</button><SkillsUsed v-if="ready" :names="body.skills" /><span v-if="!ready || !body.skills" class="ui-sp"></span>
      <span v-if="!ready" class="ch-need">{{ IDEA.pickFirst }}</span>
      <button type="button" class="ui-b1" :disabled="locked || !ready" @click="yes">{{ busy ? COMMON.busy : IDEA.writeThis }}</button></div>`,
};
