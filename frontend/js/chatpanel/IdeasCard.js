import { computed } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { KindTag, SayBar, SkillsUsed, refType } from "../ui/index.js";
import { EditText, SaidLine, SmallCheck } from "./IdeaParts.js";
import { chapterAnswer, chapterRedo, hasPick, ideaEnds, ideaText, turnEnds } from "./ideaEdits.js";
import { IDEA } from "./labels.js";

// 这一章写什么：三条建议，可以多选、改字、自己写。阶段卡上有还没写的转折点，这一章也能写它，几样能一起挑。
// 「换一批」只换没勾的；最下面一格是修改意见，写了就照意见重来。draft 见 ideaEdits.js。
export default {
  components: { EditText, KindTag, SaidLine, SayBar, SkillsUsed, SmallCheck },
  directives: { autoGrow },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = computed(() => props.card.draft);
    const locked = computed(() => props.busy || !!props.card.busy);
    const rows = computed(() =>
      idea.value.body.ideas.map((x, i) => ({
        n: i + 1,
        kinds: [...(x.advance ? [{ kind: IDEA.goalKind }] : []), ...x.kinds.map((kind) => ({ kind, text: kind === IDEA.othersView && x.viewpoint ? IDEA.viewOf(x.viewpoint) : "" }))],
        uses: x.uses.filter((it) => idea.value.names[it]).map((it) => IDEA.uses(refType(it), idea.value.names[it])),
        why: x.why,
        text: ideaText(idea.value, props.draft, i + 1),
        ends: ideaEnds(idea.value, props.draft, i + 1),
        on: !!props.draft.on[i + 1],
      })),
    );
    const toggle = (n) => !props.busy && (props.draft.on[n] = !props.draft.on[n]);
    const press = (e, n) => e.target.tagName !== "TEXTAREA" && toggle(n); // 点进那段字是要改它，不是勾
    // 改了字就是要它
    function write(n, text) {
      props.draft.texts[n] = text;
      props.draft.on[n] = true;
    }
    const goal = computed({ get: () => props.draft.goal ?? idea.value.stage.goal, set: (now) => (props.draft.goal = now) });
    const ready = computed(() => hasPick(idea.value, props.draft));
    const yes = () => emit("answer", chapterAnswer(idea.value, props.draft));
    function redo() {
      const reply = chapterRedo(idea.value, props.draft);
      props.draft.asked = reply;
      emit("answer", reply);
    }
    const ending = computed(() => turnEnds(idea.value, props.draft));
    const end = () => emit("answer", { key: "end" });
    return { idea, locked, rows, toggle, press, write, goal, ready, yes, redo, ending, end, COMMON, IDEA };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-fld"><span class="ch-fld__k">{{ IDEA.cells.goal }}</span><EditText v-model="goal" :label="IDEA.cells.goal" :busy="busy" /></div>
      <div class="ch-say">{{ IDEA.ideasHint }}</div>
      <div v-for="r in rows" :key="r.n" class="ch-sg" :class="{ 'ch-sg--on': r.on }" :data-idea="r.n" @click="press($event, r.n)">
        <button type="button" class="ch-ck" role="checkbox" :aria-checked="r.on" :aria-label="r.text" :disabled="busy" @click.stop="toggle(r.n)"><i aria-hidden="true"></i></button>
        <div class="ch-sg__main">
          <div class="ch-sg__kinds"><KindTag v-for="k in r.kinds" :key="k.kind" :kind="k.kind" :text="k.text" /></div>
          <EditText :model-value="r.text" :label="IDEA.ideaLabel(r.n)" :busy="busy" @update:model-value="write(r.n, $event)" />
          <div class="ch-sg__why"><span v-for="u in r.uses" :key="u" class="ch-use">{{ u }}</span>{{ r.why }}</div>
          <SmallCheck v-if="r.on || r.ends" :model-value="r.ends" :busy="busy" @update:model-value="draft.ends[r.n] = $event">{{ IDEA.endsStage }}</SmallCheck>
        </div></div>
      <div v-if="idea.body.turn" class="ch-sg" :class="{ 'ch-sg--on': draft.turn }" data-idea="turn" @click="!busy && (draft.turn = !draft.turn)">
        <button type="button" class="ch-ck" role="checkbox" :aria-checked="draft.turn" :aria-label="IDEA.writeTurning" :disabled="busy" @click.stop="draft.turn = !draft.turn"><i aria-hidden="true"></i></button>
        <div class="ch-sg__main"><div class="ch-sg__kinds"><span class="ui-kindtag ui-kindtag--turn"><i class="ui-turnmk ui-turnmk--s" aria-hidden="true"></i>{{ IDEA.writeTurning }}</span></div>
          <div class="ch-sg__text">{{ idea.body.turn }}</div><div class="ch-sg__why">{{ IDEA.writeTurningHint }}</div>
          <SmallCheck v-if="draft.turn" :model-value="ending" :busy="busy" @update:model-value="draft.turnEnds = $event">{{ IDEA.endsStage }}</SmallCheck></div></div>
      <textarea v-model="draft.own" v-auto-grow rows="1" class="ch-area" :placeholder="IDEA.ownHint" :aria-label="IDEA.ownHint" :disabled="busy"></textarea>
      <SmallCheck v-if="draft.own.trim()" v-model="draft.ownEnds" :busy="busy">{{ IDEA.endsStage }}</SmallCheck>
      <button type="button" class="ch-endhere" :title="IDEA.endHereTip" :disabled="locked" @click="end">{{ IDEA.endHere }}</button>
      <SaidLine :said="idea.said" />
      <SayBar v-model="draft.opinion" :hint="IDEA.chapterOpinion" :label="IDEA.opinion" :submit="IDEA.redo" :busy="locked" @submit="redo" />
    </div>
    <div class="ch-acts"><SkillsUsed :names="idea.body.skills" /><span v-if="!idea.body.skills" class="ui-sp"></span>
      <button type="button" class="ui-b2" :title="IDEA.swapTip" :disabled="locked" @click="redo">{{ IDEA.swap }}</button>
      <button type="button" class="ui-b1" :disabled="locked || !ready" @click="yes">{{ busy ? COMMON.busy : IDEA.write }}</button></div>`,
};
