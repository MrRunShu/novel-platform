import { autoGrow } from "../autogrow.js";
import { IDEA } from "./labels.js";

// AI 起草的几张卡共用的小件。

// 能直接改的一段字：平时像正文，点进去才像输入框
export const EditText = {
  directives: { autoGrow },
  props: { modelValue: { type: String, required: true }, label: { type: String, required: true }, hint: { type: String, default: "" }, busy: Boolean },
  emits: ["update:modelValue"],
  setup() {
    // 一格就是一段话：回车是写完了，不是换行。输入法选字的不算
    const onEnter = (e) => !e.isComposing && e.keyCode !== 229 && (e.preventDefault(), e.target.blur());
    return { onEnter };
  },
  template: `<textarea v-auto-grow class="ch-edt" rows="1" :value="modelValue" :aria-label="label" :placeholder="hint" :disabled="busy" @keydown.enter="onEnter" @input="$emit('update:modelValue', $event.target.value)"></textarea>`,
};

// 一句意见，AI 照它重来
export const OpinionBar = {
  directives: { autoGrow },
  props: { modelValue: { type: String, required: true }, hint: { type: String, required: true }, busy: Boolean },
  emits: ["update:modelValue", "submit"],
  setup(props, { emit }) {
    const submit = () => !props.busy && props.modelValue.trim() && emit("submit");
    const onEnter = (e) => !e.shiftKey && !e.isComposing && e.keyCode !== 229 && (e.preventDefault(), submit());
    return { submit, onEnter, IDEA };
  },
  template: `
    <div class="ch-chg">
      <textarea v-auto-grow rows="1" :value="modelValue" :placeholder="hint" :aria-label="IDEA.opinion" @keydown.enter="onEnter" @input="$emit('update:modelValue', $event.target.value)"></textarea>
      <button type="button" class="ch-chg__go" :disabled="busy || !modelValue.trim()" :title="IDEA.redo" :aria-label="IDEA.redo" @click="submit">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M4 7l4-4 4 4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg></button>
    </div>`,
};

// 一行小字，能勾能去
export const SmallCheck = {
  props: { modelValue: Boolean, busy: Boolean },
  emits: ["update:modelValue"],
  template: `<button type="button" class="ch-tick" role="checkbox" :aria-checked="modelValue" :disabled="busy" @click.stop="$emit('update:modelValue', !modelValue)"><i aria-hidden="true"></i><slot /></button>`,
};

// 「照你的意见重来过」：他说过的最后一句
export const SaidLine = {
  props: { said: { type: Array, default: () => [] } },
  setup: () => ({ IDEA }),
  template: `<div v-if="said.length" class="ch-byai ui-one" :title="said.join('\\n')">{{ IDEA.said(said.at(-1)) }}</div>`,
};
