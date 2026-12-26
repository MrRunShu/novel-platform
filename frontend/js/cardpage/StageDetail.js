import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, Glyph, useTask } from "../ui/index.js";
import StageAside from "./StageAside.js";
import StageRange from "./StageRange.js";
import StageSteps from "./StageSteps.js";
import { NEXT, STAGE } from "./labels.js";

// 展开一张阶段卡：占下半区。标题行（编号、名字、第几步到第几步、重新推演本阶段、调整范围、关），
// 左栏按章排的步（或「调整范围」），右栏阶段介绍和前后阶段。
// 会改到书的都走 perform（等结果）；看别的阶段、看某一章、关掉各有事件。换一张要换 key，从头开始。
export default {
  components: { EditInPlace, Glyph, StageAside, StageRange, StageSteps },
  props: {
    views: { type: Array, required: true }, // 全部阶段卡（stageViews）
    stageId: { type: String, required: true },
    chapters: { type: Array, required: true },
    lines: { type: Array, default: () => [] },
    perform: { type: Function, required: true },
  },
  emits: ["close", "open-stage", "open-chapter"],
  setup(props) {
    const mode = ref("steps"); // steps | range
    const repushing = ref(false);
    const keepLink = ref(true);
    const index = computed(() => props.views.findIndex((v) => v.stage.id === props.stageId));
    const view = computed(() => props.views[index.value]);
    const prev = computed(() => props.views[index.value - 1] || null);
    const next = computed(() => props.views[index.value + 1] || null);
    const { busy, error, run } = useTask();
    const stepsText = computed(() => (view.value.stepSpan ? STAGE.steps(view.value.stepSpan.from, view.value.stepSpan.to) : ""));
    const rangeText = computed(() => STAGE.range(stepsText.value, view.value.chapterSpan ? COMMON.chapters(view.value.chapterSpan.from, view.value.chapterSpan.to) : ""));
    const tag = computed(() => (view.value.stage.state === "draft" ? STAGE.draft : view.value.stage.by === "ai" ? STAGE.byAi : ""));
    const keepText = computed(() => (next.value?.stage.leadIn ? STAGE.keepLinkWith(next.value.stage.leadIn) : STAGE.keepLink));
    const rename = (text) => props.perform({ type: "edit-stage", stageId: props.stageId, field: "name", value: text });
    const applyRange = ({ first, last }) => props.perform({ type: "stage-range", stageId: props.stageId, first, last });
    const startRepush = async () => (await run(() => props.perform({ type: "repush-stage", stageId: props.stageId, keepLink: !next.value || keepLink.value }))) && (repushing.value = false);
    return { mode, repushing, keepLink, busy, error, index, view, prev, next, stepsText, rangeText, tag, keepText, rename, applyRange, startRepush, COMMON, STAGE, NEXT };
  },
  template: `
    <section v-if="view" class="ui-card cp-detail" :aria-label="view.label + ' ' + view.stage.name">
      <div class="cp-detail__head">
        <span class="cp-sno">{{ view.label }}</span>
        <EditInPlace class="cp-detail__name" data-needs="stage" :keep="'stage:' + stageId + '/name'" :value="view.stage.name || ''" :label="STAGE.name" :placeholder="STAGE.name" :save="rename" :max="30" work />
        <span class="ui-pm">{{ rangeText }}</span>
        <span v-if="tag" class="ui-kd ui-kd--ai ui-kd--s">{{ tag }}</span>
        <span class="ui-sp"></span>
        <button v-if="view.steps.length" type="button" class="ui-lk ui-lk--gray ui-lk--s" data-needs="stage" :aria-expanded="repushing" @click="repushing = !repushing; mode = 'steps'">{{ STAGE.repush }}</button>
        <button v-if="view.steps.length && views.length > 1" type="button" data-needs="stage" class="ui-lk ui-lk--s" :class="{ 'ui-lk--gray': mode !== 'range' }" :aria-pressed="mode === 'range'"
                @click="mode = mode === 'range' ? 'steps' : 'range'; repushing = false">{{ STAGE.adjust }}</button>
        <button type="button" class="ui-icon" :aria-label="STAGE.close" :title="STAGE.close" @click="$emit('close')"><Glyph name="close" /></button>
      </div>
      <div v-if="repushing" class="cp-repush">
        <span><b>{{ STAGE.repushNote(stepsText) }}</b>{{ STAGE.repushBasis }}</span>
        <button v-if="next" type="button" class="cp-check" role="checkbox" :aria-checked="keepLink" :class="{ 'cp-check--on': keepLink }" @click="keepLink = !keepLink">
          <i aria-hidden="true">{{ keepLink ? '✓' : '' }}</i>{{ keepText }}</button>
        <span v-if="next && !keepLink" class="cp-repush__warn">{{ STAGE.noKeepWarn }}</span>
        <span v-if="error" class="fm-warn" role="alert">{{ error }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-b2 ui-b2--s" :disabled="busy" @click="repushing = false">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-ai ui-ai--s" :disabled="busy" @click="startRepush">{{ busy ? COMMON.busy : NEXT.push }}</button>
      </div>
      <div class="cp-detail__body">
        <StageRange v-if="mode === 'range'" :views="views" :index="index" :apply="applyRange" @cancel="mode = 'steps'" />
        <StageSteps v-else :view="view" :chapters="chapters" :lines="lines" :perform="perform" @open-chapter="$emit('open-chapter', $event)" />
        <StageAside data-needs="stage" :view="view" :prev="prev" :next="next" :perform="perform" @open-stage="$emit('open-stage', $event)" />
      </div>
    </section>`,
};
