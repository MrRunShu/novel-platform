import { computed } from "vue";
import { COMMON, MARK } from "../labels/base.js";
import { FormActs, Glyph, Segmented, useForm } from "../ui/index.js";
import { STEP_FORM } from "./labels.js";

const OK = [{ value: true, label: MARK.ok }, { value: false, label: MARK.bad }];

// 作者自己写一步，排在最后；放在剧情路线图右侧面板的位置。选择必填，结果可以先空着，以后由 AI 接着推。
export default {
  components: { FormActs, Glyph, Segmented },
  props: {
    cardId: { type: String, required: true },
    no: { type: Number, required: true }, // 会是第几步
    save: { type: Function, required: true }, // (动作) => Promise：存上了由外面收起这张表单
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const { draft, form, save, cancel } = useForm(() => `card:${props.cardId}/step`, () => ({ event: "", choice: "", result: "", done: true }), emit);
    const missing = computed(() => COMMON.missing(!form.value.choice.trim() && STEP_FORM.choice));
    const submit = () =>
      save(({ event, choice, result, done }) => {
        const step = { event: event.trim(), choice: choice.trim(), ...(result.trim() && { result: result.trim(), done }) };
        return props.save({ type: "add-step", step });
      });
    return { draft, form, cancel, missing, submit, OK, COMMON, STEP_FORM };
  },
  template: `
    <aside class="rt-panel cp-form" :aria-label="STEP_FORM.open" data-scroll="list">
      <div class="rt-panel__head"><span class="rt-panel__no">{{ STEP_FORM.title(no) }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="COMMON.close" @click="cancel"><Glyph name="close" :size="12" /></button></div>
      <label class="rt-field"><span class="rt-field__label"><span>{{ STEP_FORM.event }}</span><em class="cp-form__req">{{ COMMON.optional }}</em></span>
        <textarea v-model="form.event" :disabled="draft.busy" class="ui-in" rows="2" :placeholder="STEP_FORM.eventHint"></textarea></label>
      <label class="rt-field"><span class="rt-field__label"><span>{{ STEP_FORM.choice }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
        <textarea v-model="form.choice" :disabled="draft.busy" class="ui-in" rows="2" :placeholder="STEP_FORM.choiceHint"></textarea></label>
      <div class="rt-field"><label class="rt-field"><span class="rt-field__label"><span>{{ STEP_FORM.result }}</span><em class="cp-form__req">{{ COMMON.optional }}</em></span>
        <textarea v-model="form.result" :disabled="draft.busy" class="ui-in" rows="2" :placeholder="STEP_FORM.resultHint"></textarea></label>
        <Segmented v-if="form.result.trim()" v-model="form.done" :options="OK" :label="STEP_FORM.result" small /></div>
      <FormActs small :submit="STEP_FORM.submit" :busy="draft.busy" :error="draft.error" :need="missing" @submit="submit" @cancel="cancel" />
    </aside>`,
};
