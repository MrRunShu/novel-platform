import { PEDIT } from "./labels.js";

// 一个不小于 0 的数：减、直接打、加，后面带单位。step 是点一下加减多少。
export default {
  props: { modelValue: { type: Number, required: true }, step: { type: Number, default: 1 }, unit: { type: String, default: "" } },
  emits: ["update:modelValue"],
  setup: () => ({ PEDIT, digits: (text) => Number(text.replace(/\D/g, "")) || 0 }),
  template: `
    <span class="wp-numbox">
      <button type="button" :aria-label="PEDIT.less" @click="$emit('update:modelValue', Math.max(0, modelValue - step))">－</button>
      <input type="text" inputmode="numeric" class="ui-num" :value="modelValue" :aria-label="PEDIT.value" @input="$emit('update:modelValue', digits($event.target.value))">
      <button type="button" :aria-label="PEDIT.more" @click="$emit('update:modelValue', modelValue + step)">＋</button><span>{{ unit }}</span></span>`,
};
