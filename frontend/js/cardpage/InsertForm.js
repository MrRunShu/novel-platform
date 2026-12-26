import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { FormActs, Glyph, useForm, useTask } from "../ui/index.js";
import { INSERT } from "./labels.js";

// 插入变故的表单，放在剧情路线图右侧面板的位置：① 出了什么意外 ② 主角怎么选，都必填。
// 「AI 生成选项」要先写了意外才能点：suggest(意外) => Promise<[几条选法]>，点一条填进去还能改。
// 填好交给 save(动作) => Promise：存上了由外面收起这张表单。
export default {
  components: { FormActs, Glyph },
  props: {
    cardId: { type: String, required: true },
    afterStepId: { type: String, default: null }, // 插在哪一步后面；null = 最前面
    afterNo: { type: Number, default: 0 }, // 那是第几步
    perform: { type: Function, required: true },
    save: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const key = () => (props.afterStepId ? `step:${props.afterStepId}` : `card:${props.cardId}`) + "/insert";
    const { draft, form, save, cancel } = useForm(key, () => ({ event: "", choice: "" }), emit);
    const options = ref([]);
    const { busy: asking, error: askError, run } = useTask();
    const missing = computed(() => COMMON.missing(!form.value.event.trim() && INSERT.eventName, !form.value.choice.trim() && INSERT.choiceName));
    const ask = () => run(async () => (options.value = await props.perform({ type: "suggest-choices", afterStepId: props.afterStepId, event: form.value.event.trim() })));
    const submit = () => save(({ event, choice }) => props.save({ type: "insert-event", afterStepId: props.afterStepId, event: event.trim(), choice: choice.trim() }));
    return { draft, form, options, asking, askError, missing, ask, submit, cancel, COMMON, INSERT };
  },
  template: `
    <aside class="rt-panel cp-form" :aria-label="INSERT.title" data-scroll="list">
      <div class="rt-panel__head"><span class="rt-panel__no">{{ INSERT.title }}</span><span class="ui-pm">{{ afterNo ? INSERT.after(afterNo) : INSERT.atStart }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="COMMON.close" @click="cancel"><Glyph name="close" :size="12" /></button></div>
      <label class="rt-field"><span class="rt-field__label"><span>{{ INSERT.event }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
        <textarea v-model="form.event" :disabled="draft.busy" class="ui-in" rows="2"></textarea></label>
      <div class="rt-field">
        <label class="rt-field"><span class="rt-field__label"><span>{{ INSERT.choice }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
          <textarea v-model="form.choice" :disabled="draft.busy" class="ui-in" rows="2"></textarea></label>
        <div data-needs="options"><button type="button" class="ui-lk ui-lk--s" :disabled="!form.event.trim() || !!asking" @click="ask">{{ asking ? INSERT.aiBusy : INSERT.ai }}</button></div>
        <span v-if="askError" class="fm-warn" role="alert">{{ askError }}</span>
        <div v-if="options.length" class="rt-opts">
          <button v-for="(o, k) in options" :key="k" type="button" class="rt-opt rt-opt--ai" @click="form.choice = o"><i class="rt-opt__dot"></i><span class="rt-opt__text">{{ o }}</span>
            <span class="rt-opt__act">{{ INSERT.pick }}</span></button>
        </div>
      </div>
      <FormActs small :submit="INSERT.submit" :busy-text="COMMON.busy" :busy="draft.busy" :error="draft.error" :need="missing" @submit="submit" @cancel="cancel" />
      <div class="rt-note">{{ INSERT.note }}</div>
    </aside>`,
};
