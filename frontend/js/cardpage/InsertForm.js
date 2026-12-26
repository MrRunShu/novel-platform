import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { FormActs, Glyph, useForm } from "../ui/index.js";
import { INSERT } from "./labels.js";

// 插入变故的表单，放在剧情路线图右侧面板的位置：① 出了什么意外 ② 主角怎么选，都必填。
// 填好交给 save(动作) => Promise：存上了由外面收起这张表单。
export default {
  components: { FormActs, Glyph },
  props: {
    cardId: { type: String, required: true },
    afterStepId: { type: String, default: null }, // 插在哪一步后面；null = 最前面
    afterNo: { type: Number, default: 0 }, // 那是第几步
    save: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const key = () => (props.afterStepId ? `step:${props.afterStepId}` : `card:${props.cardId}`) + "/insert";
    const { draft, form, save, cancel } = useForm(key, () => ({ event: "", choice: "" }), emit);
    const missing = computed(() => COMMON.missing(!form.value.event.trim() && INSERT.eventName, !form.value.choice.trim() && INSERT.choiceName));
    const submit = () => save(({ event, choice }) => props.save({ type: "insert-event", afterStepId: props.afterStepId, event: event.trim(), choice: choice.trim() }));
    return { draft, form, missing, submit, cancel, COMMON, INSERT };
  },
  template: `
    <aside class="rt-panel cp-form" :aria-label="INSERT.title" data-scroll="list">
      <div class="rt-panel__head"><span class="rt-panel__no">{{ INSERT.title }}</span><span class="ui-pm">{{ afterNo ? INSERT.after(afterNo) : INSERT.atStart }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="COMMON.close" @click="cancel"><Glyph name="close" :size="12" /></button></div>
      <label class="rt-field"><span class="rt-field__label"><span>{{ INSERT.event }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
        <textarea v-model="form.event" :disabled="draft.busy" class="ui-in" rows="2"></textarea></label>
      <label class="rt-field"><span class="rt-field__label"><span>{{ INSERT.choice }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
        <textarea v-model="form.choice" :disabled="draft.busy" class="ui-in" rows="2"></textarea></label>
      <FormActs small :submit="INSERT.submit" :busy-text="COMMON.busy" :busy="draft.busy" :error="draft.error" :need="missing" @submit="submit" @cancel="cancel" />
      <div class="rt-note">{{ INSERT.note }}</div>
    </aside>`,
};
