import { MARK, STEP } from "../labels/base.js";
import { EditInPlace, ResultMark } from "../ui/index.js";

// 一步的三格：变故 → 选择 → 结果，从左往右读。结果标「达成／未达成」，另带的新情况标「有利／不利」。
// 每格点了就地改（单行，失焦或回车就存，Esc 取消）。save 是 (哪一格, 新文字) => Promise，哪一格：event｜choice｜resultText｜extraText。
// 「达成／未达成」「有利／不利」在这里不改：那要连着后面一起看，在剧情路线图的那一步里改。
export default {
  components: { EditInPlace, ResultMark },
  props: {
    step: { type: Object, required: true }, // { event, choice, result: { ok, text, tone, extra } | null }
    save: { type: Function, required: true },
  },
  setup: () => ({ MARK, STEP }),
  template: `
    <div class="cp-cells">
      <div class="cp-cellbox cp-cellbox--event">
        <span class="cp-cellbox__label">{{ STEP.event }}</span>
        <EditInPlace :keep="'step:' + step.id + '/event'" :value="step.event || ''" :label="STEP.event" :placeholder="STEP.noEvent" :save="(text) => save('event', text)">
          <span class="cp-cellbox__text" :class="{ 'cp-cellbox__text--empty': !step.event }">{{ step.event || STEP.noEvent }}</span></EditInPlace>
      </div>
      <div class="cp-cellbox">
        <span class="cp-cellbox__label">{{ STEP.choice }}</span>
        <EditInPlace :keep="'step:' + step.id + '/choice'" :value="step.choice || ''" :label="STEP.choice" :placeholder="STEP.unpushed" :save="(text) => save('choice', text)">
          <span class="cp-cellbox__text" :class="{ 'cp-cellbox__text--empty': !step.choice }">{{ step.choice || STEP.unpushed }}</span></EditInPlace>
      </div>
      <div class="cp-cellbox">
        <span class="cp-cellbox__label">{{ STEP.result }}
          <em v-if="step.result" class="cp-okay" :class="{ 'cp-okay--no': !step.result.ok }">{{ step.result.ok ? MARK.ok : MARK.bad }}</em></span>
        <template v-if="step.result">
          <EditInPlace :keep="'step:' + step.id + '/resultText'" :value="step.result.text || ''" :label="STEP.result" :save="(text) => save('resultText', text)">
            <span class="cp-cellbox__text" :class="{ 'cp-cellbox__text--empty': !step.result.text }">{{ step.result.text || STEP.result }}</span></EditInPlace>
          <div v-if="step.result.tone" class="cp-cellbox__extra">
            <span class="cp-cellbox__extrahead"><ResultMark :kind="step.result.tone === 'good' ? 'up' : 'down'" />{{ STEP.extra }} · {{ step.result.tone === 'good' ? MARK.up : MARK.down }}</span>
            <EditInPlace :keep="'step:' + step.id + '/extraText'" :value="step.result.extra || ''" :label="STEP.extra" :save="(text) => save('extraText', text)">
              <span class="cp-cellbox__text cp-cellbox__text--extra">{{ step.result.extra }}</span></EditInPlace>
          </div>
        </template>
        <span v-else class="cp-cellbox__text cp-cellbox__text--empty">{{ STEP.unpushed }}</span>
      </div>
    </div>`,
};
