import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, StateBlock, useDraft, useTask } from "../ui/index.js";
import StepCells from "./StepCells.js";
import { DRAFT, STAGE } from "./labels.js";

const MIN_CHAPTERS = 1;
const MAX_CHAPTERS = 12;

// AI 展开出来的草稿：左边是梗概原文（能补一句要求重新展开），右边一张阶段卡一框（淡黄），名字、概括、预计章数、每一步都能改。
// 底下「忽略」「采纳 N 张」。采纳以后同一处变成绿框，给「分章」「前往写作」。
// 会改到书的都走 perform（等结果），没做成的原因写在底下那一行；「前往写作」发 done。
export default {
  components: { EditInPlace, StateBlock, StepCells },
  props: {
    cardId: { type: String, required: true },
    // { state: "draft" | "accepted", premise, stages: [{ id, name, intro, estChapters, steps }] }
    draft: { type: Object, required: true },
    labels: { type: Array, required: true }, // 每张草稿的编号（⑤⑥⑦），和 draft.stages 一一对应
    stepNumbers: { type: Object, required: true }, // Map：步的 id → 第几步
    afterName: { type: String, default: "" }, // 加在哪一张后面：「④ 魔王军干部」
    perform: { type: Function, required: true },
  },
  emits: ["done"],
  setup(props) {
    const { busy, error, run } = useTask();
    const act = (type) => run(() => props.perform({ type }));
    // 重新展开前补的一句要求；asking 为空 = 还没点「重新展开」
    const { draft: asking, open: askMore, save, drop: stopAsking } = useDraft(() => `card:${props.cardId}/ask`, () => "");
    const accepted = computed(() => props.draft.state === "accepted");
    const count = computed(() => props.draft.stages.length);
    const where = computed(() => {
      const l = props.labels;
      return DRAFT.where(props.afterName, l.length > 1 ? `${l[0]}–${l[l.length - 1]}` : l[0] || "");
    });
    const edit = (stage, field) => (text) => props.perform({ type: "edit-draft-stage", stageId: stage.id, field, value: text });
    const editStep = (step) => (field, text) => props.perform({ type: "edit-draft-step", stepId: step.id, field, value: text });
    const setEstimate = (stage, n) => run(() => edit(stage, "estChapters")(Math.max(MIN_CHAPTERS, Math.min(MAX_CHAPTERS, n))));
    const reExpand = () => save((ask) => props.perform({ type: "stage-expand", premise: props.draft.premise, ask: ask.trim() }));
    return { busy, error, act, asking, askMore, stopAsking, accepted, count, where, edit, editStep, setEstimate, reExpand, COMMON, DRAFT, STAGE, MIN_CHAPTERS, MAX_CHAPTERS };
  },
  template: `
    <section class="ui-card cp-draft" :aria-label="DRAFT.title(count)">
      <div class="cp-detail__head">
        <span class="cp-compose__title">{{ accepted ? DRAFT.accepted(count) : DRAFT.title(count) }}</span>
        <span v-if="!accepted" class="ui-kd ui-kd--ai">{{ DRAFT.tag }}</span><span v-if="!accepted && count" class="ui-pm cp-draft__where">{{ where }}</span>
      </div>
      <div class="cp-draft__body">
        <div class="cp-draft__left" data-scroll="list">
          <div class="cp-compose__label"><b>{{ DRAFT.source }}</b><span>{{ DRAFT.sourceHint }}</span></div>
          <div class="cp-source">{{ draft.premise }}</div>
          <template v-if="!accepted">
            <input v-if="asking" v-model="asking.now" class="ui-in ui-in--s" type="text" :aria-label="DRAFT.reExpandAsk" :placeholder="DRAFT.reExpandAsk"
                   :disabled="asking.busy" @keydown.enter="!$event.isComposing && reExpand()">
            <span v-if="asking && asking.error" class="fm-warn" role="alert">{{ asking.error }}</span>
            <div class="cp-draft__re">
              <button type="button" class="ui-b2 ui-b2--s" :disabled="busy || (asking && asking.busy)" @click="asking ? reExpand() : askMore()">{{ asking && asking.busy ? COMMON.busy : DRAFT.reExpand }}</button>
              <button v-if="asking" type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="stopAsking">{{ COMMON.cancel }}</button>
            </div>
          </template>
        </div>
        <div class="cp-draft__right" :class="{ 'cp-draft__right--busy': busy }" data-scroll="list">
          <StateBlock v-if="!count" kind="empty" :text="DRAFT.noStages" />
          <article v-for="(g, i) in draft.stages" :key="g.id" class="cp-draftcard" :class="{ 'cp-draftcard--ok': accepted }" :data-draft="g.id">
            <div class="cp-draftcard__head">
              <span class="cp-sno">{{ labels[i] }}</span>
              <EditInPlace class="cp-draftcard__name" :keep="'stage:' + g.id + '/name'" :value="g.name || ''" :label="STAGE.name" :placeholder="STAGE.name" :save="edit(g, 'name')" :max="30" work />
              <EditInPlace class="cp-draftcard__intro" :keep="'stage:' + g.id + '/intro'" :value="g.intro || ''" :label="DRAFT.intro" :placeholder="DRAFT.introEmpty" :save="edit(g, 'intro')" />
              <span class="ui-sp"></span>
              <span class="cp-estimate"><span class="cp-lab">{{ DRAFT.estimate }}</span>
                <button type="button" class="cp-estimate__btn" :disabled="busy || accepted || g.estChapters <= MIN_CHAPTERS" :aria-label="DRAFT.fewer" @click="setEstimate(g, g.estChapters - 1)">−</button>
                <b class="ui-num">{{ g.estChapters }}</b>
                <button type="button" class="cp-estimate__btn" :disabled="busy || accepted || g.estChapters >= MAX_CHAPTERS" :aria-label="DRAFT.more" @click="setEstimate(g, g.estChapters + 1)">＋</button>
                <span class="cp-lab">{{ DRAFT.chapterUnit }}</span></span>
            </div>
            <div v-for="s in g.steps" :key="s.id" class="cp-draftstep"><span class="cp-step__no">{{ STAGE.stepNo(stepNumbers.get(s.id)) }}</span><StepCells :step="s" :save="editStep(s)" /></div>
          </article>
        </div>
      </div>
      <div class="cp-draft__foot">
        <span v-if="error" class="cp-draft__note fm-warn" role="alert">{{ error }}</span>
        <template v-if="accepted">
          <span class="ui-sp"></span>
          <button type="button" class="ui-b2" :disabled="busy" @click="act('plan-chapters')">{{ DRAFT.plan }}</button>
          <button type="button" class="ui-b1" @click="$emit('done')">{{ COMMON.goWrite }}</button>
        </template>
        <template v-else>
          <span v-if="!error" class="cp-draft__note">{{ DRAFT.footer }}</span><span class="ui-sp"></span>
          <button type="button" class="ui-b2" :disabled="busy" @click="act('draft-drop')">{{ COMMON.ignore }}</button>
          <button type="button" class="ui-b1" :disabled="busy || !count" @click="act('draft-accept')">{{ busy ? COMMON.busy : DRAFT.accept(count) }}</button>
        </template>
      </div>
    </section>`,
};
