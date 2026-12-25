import { computed } from "vue";
import { EditInPlace, Glyph, LineChip, ResultMark, lineMap, refOf } from "../ui/index.js";
import { COMMON, STEP, circled } from "../labels/base.js";
import CardStrip from "./CardStrip.js";
import { NEXT, PEEK, VOLUME } from "./labels.js";

// 点开的那张故事卡（和整卷路线图二选一）：左边它的阶段卡，右边它的每一步。只看，改剧情去故事卡页。
// 没推演的卡：接在谁后面、故事梗概、「开始推演」。
// 去故事卡页、阶段卡、某一步、线库都发 go，带引用；另有 move(-1｜1)、remove、close。
export default {
  components: { CardStrip, EditInPlace, Glyph, LineChip, ResultMark },
  props: {
    card: { type: Object, required: true },
    previous: { type: Object, default: null }, // 前一张卡
    last: Boolean,
    lines: { type: Array, required: true },
    rename: { type: Function, required: true },
    busy: Boolean,
    closable: Boolean,
  },
  emits: ["go", "move", "remove", "close"],
  setup(props) {
    const lineOf = computed(() => lineMap(props.lines));
    const progress = computed(() => {
      const { chapters, done, lastWritten, left } = props.card;
      if (!chapters?.total) return COMMON.noChapter;
      return done ? PEEK.done(chapters.total) : chapters.done ? PEEK.writing(lastWritten, left) : PEEK.planned(chapters.total);
    });
    // 没有归进任何阶段卡的步（刚推完还没分）不进这一排
    const stages = computed(() =>
      props.card.stages.map((stage, i) => {
        const steps = props.card.steps.filter((s) => s.stageId === stage.id);
        const written = steps.findIndex((s) => !s.written);
        return { id: stage.id, no: circled(i + 1), name: stage.name, note: stage.intro, steps, writtenSteps: written < 0 ? steps.length : written, chapters: stage.chapters || null };
      }),
    );
    const current = computed(() => (props.card.done ? "" : stages.value.find((s) => s.steps.length && s.writtenSteps < s.steps.length)?.id || ""));
    const before = computed(() => [...(props.previous?.steps || [])].reverse().find((s) => s.event) || null);
    const numberOf = (id) => props.card.steps.findIndex((s) => s.id === id) + 1;
    return { lineOf, progress, stages, current, before, numberOf, refOf, PEEK, VOLUME, STEP, COMMON, NEXT };
  },
  template: `
    <section class="ui-card vp-peek" :aria-label="PEEK.label">
      <div class="vp-peekhead"><span class="vp-no vp-no--big">{{ card.no }}</span>
        <EditInPlace class="vp-rename" :keep="refOf('card', card.id) + '/name'" :value="card.name" :label="COMMON.cardName" :placeholder="VOLUME.unnamed" :save="rename" :max="40" buttons work><template #view="{ edit }">
          <span class="vp-peekname ui-one" :class="{ 'vp-unnamed': !card.name }" :title="card.name">{{ card.name || VOLUME.unnamed }}</span>
          <button type="button" class="ui-icon ui-icon--s" :title="VOLUME.rename" :aria-label="VOLUME.rename" @click="edit"><Glyph name="edit" /></button></template></EditInPlace>
        <span class="ui-sp"></span>
        <button type="button" class="ui-lk ui-lk--gray ui-lk--s" :disabled="busy || !card.index" @click="$emit('move', -1)">{{ PEEK.back }}</button>
        <button type="button" class="ui-lk ui-lk--gray ui-lk--s" :disabled="busy || last" @click="$emit('move', 1)">{{ PEEK.forward }}</button>
        <button type="button" class="ui-lk ui-lk--del ui-lk--s" :disabled="busy" @click="$emit('remove')">{{ VOLUME.remove }}</button>
        <button v-if="card.pushed" type="button" class="ui-b1 ui-b1--s vp-go" @click="$emit('go', refOf('card', card.id))">{{ PEEK.open }}</button>
        <button v-if="closable" type="button" class="ui-icon" :title="PEEK.close" :aria-label="PEEK.close" @click="$emit('close')"><Glyph name="close" /></button></div>
      <template v-if="card.pushed">
        <div class="vp-sum"><span>{{ PEEK.progress }}</span><b>{{ progress }}</b>
          <template v-if="card.name && card.premise"><span>{{ PEEK.premise }}</span><b class="ui-one" :title="card.premise">{{ card.premise }}</b></template></div>
        <div class="vp-peekbody">
          <div class="vp-stages" data-scroll>
            <span class="vp-lab">{{ PEEK.stages(stages.length) }}<span>{{ stages.length ? PEEK.stagesHint : '' }}</span></span>
            <CardStrip v-if="stages.length" :key="card.id" :groups="stages" :lines="lines" :current="current" small :tip="PEEK.stagesHint" :step-no="numberOf"
                       @pick="$emit('go', refOf('stage', $event))" @go="$emit('go', $event)" @locate="$emit('go', refOf('step', $event))" />
            <span v-else class="vp-hint">{{ PEEK.noStages }}</span></div>
          <div class="vp-steps" data-scroll>
            <span class="vp-lab">{{ PEEK.steps(card.steps.length) }}<span>{{ PEEK.stepsHint }}</span></span>
            <button v-for="(s, i) in card.steps" :key="s.id" type="button" class="vp-step" :class="{ 'vp-todo': !s.written }" @click="$emit('go', refOf('step', s.id))">
              <span class="vp-stepno">{{ i + 1 }}</span><i class="vp-stepdot" :style="{ '--vp-line': lineOf.get(s.lineId)?.color }"></i>
              <span class="vp-stepbody"><span class="vp-event">{{ s.event || STEP.noEvent }}</span><span class="vp-after">
                <span class="vp-picked"><Glyph name="bent" :size="13" />{{ s.choice || PEEK.unchosen }}</span>
                <span v-if="s.result"><ResultMark :kind="s.result.ok ? 'ok' : 'bad'" />{{ s.result.text }}</span>
                <span v-if="s.result && s.result.tone"><ResultMark :kind="s.result.tone === 'good' ? 'up' : 'down'" />{{ s.result.extra }}</span></span></span>
              <LineChip v-if="lineOf.get(s.lineId)" :line="lineOf.get(s.lineId)" look="tag" /></button></div>
        </div>
      </template>
      <div v-else class="vp-raw" data-scroll>
        <div v-if="before" class="vp-before"><span class="vp-hint">{{ PEEK.after(previous.no) }}</span>
          <span class="vp-beforeline"><i class="vp-star"></i><span>{{ before.event }}</span><template v-if="before.choice"><Glyph name="bent" :size="14" /><span>{{ before.choice }}</span></template></span></div>
        <span class="vp-hint">{{ PEEK.premise }}</span><div class="vp-say">{{ card.premise || PEEK.noPremise }}</div>
        <button type="button" class="ui-b1" @click="$emit('go', refOf('card', card.id))">{{ NEXT.start }}</button><div class="vp-hint">{{ PEEK.hint }}</div></div>
    </section>`,
};
