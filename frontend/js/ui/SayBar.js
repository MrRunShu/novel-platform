import { onMounted, ref } from "vue";
import { autoGrow } from "../autogrow.js";

// 一句意见：一行浅底，字多了自己长高，右边圆形的提交钮。回车就交，Shift+回车换行；输入法选字的不算。
export default {
  directives: { autoGrow },
  props: {
    modelValue: { type: String, required: true },
    hint: { type: String, required: true },
    label: { type: String, required: true },
    submit: { type: String, required: true }, // 提交钮停上去写什么
    busy: Boolean,
    autofocus: Boolean,
  },
  emits: ["update:modelValue", "submit"],
  setup(props, { emit }) {
    const input = ref(null);
    onMounted(() => props.autofocus && input.value.focus());
    const send = () => !props.busy && props.modelValue.trim() && emit("submit");
    const onEnter = (e) => !e.shiftKey && !e.isComposing && e.keyCode !== 229 && (e.preventDefault(), send());
    return { input, send, onEnter };
  },
  template: `
    <div class="ui-say">
      <textarea ref="input" v-auto-grow rows="1" :value="modelValue" :placeholder="hint" :aria-label="label" @keydown.enter="onEnter" @input="$emit('update:modelValue', $event.target.value)"></textarea>
      <slot />
      <button type="button" class="ui-say__go" :disabled="busy || !modelValue.trim()" :title="submit" :aria-label="submit" @click="send">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M4 7l4-4 4 4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg></button>
    </div>`,
};
