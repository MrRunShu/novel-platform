import { computed } from "vue";
import { COMMON, CREATE } from "../labels/base.js";

// 新故事卡、新卷、新小说的填写内容和校验，不管外框（外框是 FormPopover 或 Dialog）。
// 三种东西只有文字和「有没有梗概一栏」不同，都在 labels/base.js 的 CREATE 里。
// 用 v-model 收发 { premise, name }：外面要知道打没打过字（isDirty），也要能把 AI 挑中的梗概填进来。
export const emptyDraft = () => ({ premise: "", name: "" });
export const isDirty = (draft) => !!(draft.premise.trim() || draft.name.trim());

export default {
  props: {
    kind: { type: String, required: true }, // card | volume | book
    modelValue: { type: Object, required: true },
    where: { type: String, default: "" }, // 建好以后放在哪，标题下的小字
    names: { type: Array, default: () => [] }, // 已有的名字，重名只提醒不拦
    busy: Boolean,
    error: { type: String, default: "" },
    canAi: Boolean, // 这一页有聊天栏，能让 AI 给几个梗概
  },
  emits: ["update:modelValue", "submit", "cancel", "ai"],
  setup(props, { emit }) {
    const text = computed(() => CREATE[props.kind]);
    const missing = computed(() => (text.value.premise && !props.modelValue.premise.trim() ? CREATE.missing(text.value.premise) : ""));
    const duplicate = computed(() => !!props.modelValue.name.trim() && props.names.includes(props.modelValue.name.trim()));
    const set = (field, value) => emit("update:modelValue", { ...props.modelValue, [field]: value });
    const submit = () => {
      if (missing.value || props.busy) return;
      emit("submit", { premise: props.modelValue.premise.trim(), name: props.modelValue.name.trim() });
    };
    // 输入法选字时的回车不算；梗概是多行的，回车换行，Ctrl+回车提交
    const onEnter = (e, multiline) => {
      if (e.isComposing || (multiline && !(e.ctrlKey || e.metaKey))) return;
      e.preventDefault();
      submit();
    };
    return { text, missing, duplicate, set, submit, onEnter, COMMON, CREATE };
  },
  template: `
    <form class="fm" @submit.prevent="submit">
      <div v-if="where" class="fm-hint fm-hint--where">{{ where }}</div>
      <label v-if="text.premise" class="fm-f">
        <span class="fm-lb">{{ text.premise }}<span class="fm-lb__req">{{ COMMON.required }}</span><span class="ui-sp"></span>
          <button v-if="canAi && text.ai" type="button" class="ui-lk ui-lk--s fm-lb__ai" :disabled="busy" @click="$emit('ai')">{{ text.ai }}</button></span>
        <textarea class="ui-in ui-in--work" rows="3" :value="modelValue.premise" :aria-label="text.premise" :placeholder="text.premiseExample || null" :disabled="busy"
                  @input="set('premise', $event.target.value)" @keydown.enter="onEnter($event, true)"></textarea>
      </label>
      <label class="fm-f">
        <span class="fm-lb">{{ text.name }}<span class="fm-lb__opt">{{ text.nameHint }}</span></span>
        <input type="text" class="ui-in ui-in--work" :value="modelValue.name" :aria-label="text.name" :disabled="busy" maxlength="40"
               @input="set('name', $event.target.value)" @keydown.enter="onEnter($event, false)">
        <span v-if="duplicate" class="fm-warn">{{ CREATE.duplicate }}</span>
      </label>
      <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
      <div class="fm-acts"><span v-if="missing" class="fm-need">{{ missing }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-b2" :disabled="busy" @click="$emit('cancel')">{{ COMMON.cancel }}</button>
        <button type="submit" class="ui-b1" :disabled="busy || !!missing">{{ busy ? text.busy : text.submit }}</button>
      </div>
    </form>`,
};
