import { computed, nextTick, ref } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { KindTag, SayBar, SkillsUsed, refType } from "../ui/index.js";
import { EditText, SaidLine } from "./IdeaParts.js";
import { OWN, chapterAnswer, chapterRedo, hasPick, ideaText, modeOf, pickedIn } from "./ideaEdits.js";
import { IDEA } from "./labels.js";

// 定这一章，两边：先是他自己写的框，一句话也行；点「让 AI 出主意」才有三条，可以多选、改字、换一批、写意见重提。
// 换到另一边时两边的字、勾都还在，没看着的那一边会带上什么，写一行说清。阶段卡上有还没写的转折点，两边都能勾上写它。
// 空框（app/chapterBox.js 摆的）和 AI 提好的那一份（待处理里的 chapter_ideas）是同一张卡，差别只是有没有主意。draft 见 ideaEdits.js。
export default {
  components: { EditText, KindTag, SaidLine, SayBar, SkillsUsed },
  directives: { autoGrow },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = computed(() => props.card.draft);
    const locked = computed(() => props.busy || !!props.card.busy);
    const byHand = computed(() => modeOf(idea.value, props.draft) === OWN);
    const rows = computed(() =>
      idea.value.body.ideas.map((x, i) => ({
        n: i + 1,
        kinds: [...(x.advance ? [{ kind: IDEA.goalKind }] : []), ...x.kinds.map((kind) => ({ kind, text: kind === IDEA.othersView && x.viewpoint ? IDEA.viewOf(x.viewpoint) : "" }))],
        uses: x.uses.filter((it) => idea.value.names[it]).map((it) => IDEA.uses(refType(it), idea.value.names[it])),
        why: x.why,
        text: ideaText(idea.value, props.draft, i + 1),
        on: !!props.draft.on[i + 1],
      })),
    );
    const picks = computed(() => pickedIn(idea.value, props.draft).length);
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
    const box = ref(null);
    async function toOwn() {
      props.draft.mode = OWN;
      await nextTick();
      box.value.focus();
    }
    const toIdeas = () => (idea.value.body.ideas.length ? (props.draft.mode = "ideas") : redo());
    const end = () => emit("answer", { key: "end" });
    return { idea, locked, byHand, rows, picks, toggle, press, write, goal, ready, yes, redo, box, toOwn, toIdeas, end, COMMON, IDEA };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-fld"><span class="ch-fld__k">{{ IDEA.cells.goal }}</span><EditText v-model="goal" :label="IDEA.cells.goal" :busy="busy" /></div>
      <template v-if="byHand">
        <div v-if="card.filled" class="ch-say">{{ card.filled }}</div>
        <textarea ref="box" v-model="draft.own" v-auto-grow rows="4" class="ch-area ch-area--tall ch-area--own" :placeholder="IDEA.ownHint" :aria-label="IDEA.ownLabel" :disabled="busy"></textarea>
        <div v-if="picks" class="ch-say">{{ IDEA.withPicks(picks) }}<button type="button" class="ch-x ch-x--go" :disabled="busy" @click="draft.on = {}">{{ IDEA.without }}</button></div>
      </template>
      <template v-else>
        <div class="ch-say">{{ IDEA.ideasHint }}</div>
        <div v-for="r in rows" :key="r.n" class="ch-sg" :class="{ 'ch-sg--on': r.on }" :data-idea="r.n" @click="press($event, r.n)">
          <button type="button" class="ch-ck" role="checkbox" :aria-checked="r.on" :aria-label="r.text" :disabled="busy" @click.stop="toggle(r.n)"><i aria-hidden="true"></i></button>
          <div class="ch-sg__main">
            <div class="ch-sg__kinds"><KindTag v-for="k in r.kinds" :key="k.kind" :kind="k.kind" :text="k.text" /></div>
            <EditText :model-value="r.text" :label="IDEA.ideaLabel(r.n)" :busy="busy" @update:model-value="write(r.n, $event)" />
            <div class="ch-sg__why"><span v-for="u in r.uses" :key="u" class="ch-use">{{ u }}</span>{{ r.why }}</div>
          </div></div>
        <div v-if="draft.own.trim()" class="ch-say ui-one" :title="draft.own">{{ IDEA.withOwn(draft.own.trim()) }}</div>
      </template>
      <div v-if="idea.body.turn" class="ch-sg" :class="{ 'ch-sg--on': draft.turn }" data-idea="turn" @click="!busy && (draft.turn = !draft.turn)">
        <button type="button" class="ch-ck" role="checkbox" :aria-checked="draft.turn" :aria-label="IDEA.writeTurning" :disabled="busy" @click.stop="draft.turn = !draft.turn"><i aria-hidden="true"></i></button>
        <div class="ch-sg__main"><div class="ch-sg__kinds"><span class="ui-kindtag ui-kindtag--turn"><i class="ui-turnmk ui-turnmk--s" aria-hidden="true"></i>{{ IDEA.writeTurning }}</span></div>
          <div class="ch-sg__text">{{ idea.body.turn }}</div><div class="ch-sg__why">{{ IDEA.writeTurningHint }}</div></div></div>
      <template v-if="!byHand"><SaidLine :said="idea.said" />
        <SayBar v-model="draft.opinion" :hint="IDEA.chapterOpinion" :label="IDEA.opinion" :submit="IDEA.redo" :busy="locked" @submit="redo" /></template>
    </div>
    <div class="ch-acts">
      <button v-if="byHand" type="button" class="ui-lk ui-lk--s ch-acts__left" :disabled="locked" @click="toIdeas">{{ IDEA.askIdeas }}</button>
      <button v-else type="button" class="ui-lk ui-lk--s ch-acts__left" :disabled="busy" @click="toOwn">{{ IDEA.byHand }}</button>
      <SkillsUsed v-if="!byHand" :names="idea.body.skills" /><span v-if="byHand || !idea.body.skills" class="ui-sp"></span>
      <button v-if="byHand" type="button" class="ui-lk ui-lk--s ui-lk--gray" :title="IDEA.endHereTip" :disabled="locked" @click="end">{{ IDEA.endHere }}</button>
      <button v-else type="button" class="ui-b2" :title="IDEA.swapTip" :disabled="locked" @click="redo">{{ IDEA.swap }}</button>
      <button type="button" class="ui-b1" :disabled="locked || !ready" @click="yes">{{ busy ? COMMON.busy : IDEA.next }}</button></div>`,
};
