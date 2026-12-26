import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, StateBlock, useForm, useTask } from "../ui/index.js";
import { COMPOSE } from "./labels.js";

// 写一张阶段卡的梗概（一句或一大段）。「仅保存」只留梗概，「AI 展开」交给 AI。
// 展开中：原文留在上面，下面四步进度，能停；停了、出错了梗概都还在。
// draft 是外面给的现状：null（还没开始）或 { state: "expanding" | "failed", premise, progress（正在做第几步，从 0 数）, error }。
export default {
  components: { Glyph, StateBlock },
  props: {
    cardId: { type: String, required: true },
    stage: { type: Object, required: true }, // 哪一张：{ id, premise }；id 空 = 新加的
    label: { type: String, required: true }, // 第几张（①）
    draft: { type: Object, default: null },
    closable: Boolean, // 空白卡上没有「关」：不写梗概就没有别的可看
    perform: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    // 停止、出错、忽略草稿以后回到这里：框里是当时那段话
    const { draft: form, save: store, cancel } = useForm(() => (props.stage.id ? `stage:${props.stage.id}/premise` : `card:${props.cardId}/stage`), () => props.draft?.premise || props.stage.premise, emit);
    const { busy: stopping, error: stopError, run } = useTask();
    const expanding = computed(() => props.draft?.state === "expanding");
    const ready = computed(() => !!form.value.now.trim() && !form.value.busy);
    const saveOnly = () => store((text) => props.perform({ type: "stage-save", stageId: props.stage.id, premise: text.trim() }));
    const expand = () => store((text) => props.perform({ type: "stage-expand", stageId: props.stage.id, premise: text.trim() }));
    const remove = () => run(() => props.perform({ type: "delete-stage", stageId: props.stage.id }));
    const stop = () => run(() => props.perform({ type: "stop" }));
    return { form, expanding, ready, saveOnly, expand, remove, stop, stopping, stopError, cancel, COMMON, COMPOSE };
  },
  template: `
    <section class="ui-card cp-compose" :aria-label="COMPOSE.title">
      <div class="cp-detail__head">
        <span class="cp-sno">{{ label }}</span><span class="cp-compose__title">{{ COMPOSE.title }}</span><span v-if="expanding" class="ui-pm">{{ COMPOSE.expanding }}</span><span class="ui-sp"></span>
        <button v-if="closable && !expanding" type="button" class="ui-icon" :aria-label="COMMON.close" :title="COMMON.close" @click="cancel"><Glyph name="close" /></button>
      </div>
      <div class="cp-compose__body" data-scroll="list">
        <div class="cp-compose__label"><b>{{ COMPOSE.label }}</b><span>{{ expanding ? COMPOSE.kept : COMPOSE.hint }}</span></div>
        <template v-if="expanding">
          <div class="cp-source">{{ draft.premise }}</div>
          <div class="cp-progress" role="status">
            <div v-for="(s, i) in COMPOSE.steps" :key="i" class="cp-progress__step" :class="{ 'cp-progress__step--done': i < draft.progress, 'cp-progress__step--now': i === draft.progress }">
              <i aria-hidden="true">{{ i < draft.progress ? '✓' : '' }}</i>{{ s }}</div>
            <div class="cp-progress__acts"><button type="button" class="ui-b2 ui-b2--s" :disabled="stopping" @click="stop">{{ stopping ? COMMON.busy : COMMON.stop }}</button><span>{{ stopError || COMPOSE.stopNote }}</span></div>
          </div>
        </template>
        <template v-else>
          <textarea v-model="form.now" class="cp-compose__input" :disabled="form.busy" rows="2" :aria-label="COMPOSE.label" :placeholder="COMPOSE.example"></textarea>
          <StateBlock v-if="draft && draft.state === 'failed'" kind="error" :text="draft.error" @retry="expand" />
          <span v-if="form.error" class="fm-warn" role="alert">{{ form.error }}</span>
          <div class="cp-compose__acts">
            <button v-if="stage.id" type="button" class="ui-lk ui-lk--del" :disabled="form.busy || stopping" @click="remove">{{ COMMON.remove }}</button><span v-if="stopError" class="fm-warn" role="alert">{{ stopError }}</span>
            <span v-if="!form.now.trim()" class="cp-compose__need">{{ COMPOSE.missing }}</span><span class="ui-sp"></span>
            <button v-if="closable" type="button" class="ui-lk ui-lk--gray" :disabled="form.busy" @click="cancel">{{ COMMON.cancel }}</button>
            <button type="button" class="ui-b2" :disabled="!ready" @click="saveOnly">{{ COMPOSE.saveOnly }}</button>
            <button type="button" class="ui-ai" :disabled="!ready" @click="expand">{{ COMPOSE.expand }}</button>
          </div>
        </template>
      </div>
    </section>`,
};
