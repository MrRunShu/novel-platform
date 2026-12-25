import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, useTask } from "../ui/index.js";
import { STAGE } from "./labels.js";
import { firstSentence } from "./model.js";

// 展开一张阶段卡时的右栏：AI 重写待确认、待检查两个提示框，阶段介绍（一大块，能写几段），与前后阶段（中间发生的事能改能清空）。
// 改字、确认、已检查都走 perform（等结果）；点前后阶段发 open-stage。
export default {
  components: { EditInPlace },
  props: {
    view: { type: Object, required: true },
    prev: { type: Object, default: null }, // 上一张、下一张（stageViews 的项）
    next: { type: Object, default: null },
    perform: { type: Function, required: true },
  },
  emits: ["open-stage"],
  setup(props) {
    const { busy, error, run } = useTask();
    const stage = computed(() => props.view.stage);
    const rewritten = computed(() => (stage.value.rewritten || []).map((f) => STAGE.rewrittenField[f] || f).join("、"));
    const edit = (stageId, field) => (text) => props.perform({ type: "edit-stage", stageId, field, value: text });
    const settle = (type) => run(() => props.perform({ type, stageId: stage.value.id }));
    return { busy, error, stage, rewritten, edit, settle, firstSentence, COMMON, STAGE };
  },
  template: `
    <aside class="cp-aside" data-scroll="list">
      <div v-if="rewritten" class="cp-box"><b>{{ STAGE.rewritten(rewritten) }}</b><span>{{ STAGE.rewrittenNote }}</span>
        <button type="button" class="ui-b2 ui-b2--s" :disabled="busy" @click="settle('confirm-rewrite')">{{ COMMON.confirm }}</button></div>
      <div v-if="stage.needsCheck" class="cp-box cp-box--check"><b>{{ STAGE.check }}</b><span>{{ STAGE.checkNote }}</span>
        <button type="button" class="ui-b2 ui-b2--s" :disabled="busy" @click="settle('stage-checked')">{{ STAGE.checked }}</button></div>
      <div v-if="error" class="fm-warn" role="alert">{{ error }}</div>

      <div class="cp-aside__sec">
        <span class="cp-lab">{{ STAGE.intro }}</span>
        <EditInPlace class="cp-aside__intro" :keep="'stage:' + stage.id + '/intro'" :value="stage.intro || ''" :label="STAGE.intro" :placeholder="STAGE.introEmpty" :save="edit(stage.id, 'intro')" multiline work>
          <span class="cp-aside__introtext" :class="{ 'cp-aside__introtext--empty': !stage.intro }">{{ stage.intro || STAGE.introEmpty }}</span></EditInPlace>
      </div>

      <div class="cp-aside__sec">
        <span class="cp-lab">{{ STAGE.around }}</span>
        <div class="cp-chain">
          <button v-if="prev" type="button" class="cp-chain__stage" @click="$emit('open-stage', prev.stage.id)">
            <u>{{ STAGE.prev }}</u><b class="ui-one">{{ prev.label }} {{ prev.stage.name }}</b><span class="ui-one">{{ firstSentence(prev.stage.intro) }}</span></button>
          <span v-else class="cp-chain__end">{{ STAGE.first }}</span>
          <div v-if="prev" class="cp-chain__link" :class="{ 'cp-chain__link--event': stage.leadIn }">
            <EditInPlace :keep="'stage:' + stage.id + '/leadIn'" :value="stage.leadIn || ''" :label="STAGE.between" :placeholder="STAGE.betweenEmpty" :save="edit(stage.id, 'leadIn')">
              <span class="cp-chain__event" :class="{ 'cp-chain__event--empty': !stage.leadIn }">{{ stage.leadIn || STAGE.betweenEmpty }}</span></EditInPlace>
          </div>
          <div class="cp-chain__stage cp-chain__stage--self"><u>{{ STAGE.self }}</u><b class="ui-one">{{ view.label }} {{ stage.name }}</b></div>
          <div v-if="next" class="cp-chain__link" :class="{ 'cp-chain__link--event': next.stage.leadIn }">
            <EditInPlace :keep="'stage:' + next.stage.id + '/leadIn'" :value="next.stage.leadIn || ''" :label="STAGE.between" :placeholder="STAGE.betweenEmpty" :save="edit(next.stage.id, 'leadIn')">
              <span class="cp-chain__event" :class="{ 'cp-chain__event--empty': !next.stage.leadIn }">{{ next.stage.leadIn || STAGE.betweenEmpty }}</span></EditInPlace>
          </div>
          <button v-if="next" type="button" class="cp-chain__stage" @click="$emit('open-stage', next.stage.id)">
            <u>{{ STAGE.next }}</u><b class="ui-one">{{ next.label }} {{ next.stage.name }}</b><span class="ui-one">{{ firstSentence(next.stage.intro) }}</span></button>
          <span v-else class="cp-chain__end">{{ STAGE.last }}</span>
        </div>
      </div>
    </aside>`,
};
