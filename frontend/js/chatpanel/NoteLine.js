import { nextTick, ref, watch } from "vue";
import { CARD } from "./labels.js";

// 给一样东西写的一句意见：写的时候是一行输入框，写完收成一句批注，点它接着改。样子只在这里和 .ch-note 里
export default {
  props: { modelValue: { type: String, default: "" }, open: Boolean, name: { type: String, required: true }, busy: Boolean },
  emits: ["update:modelValue", "open", "done"],
  setup(props, { emit }) {
    const input = ref(null);
    watch(() => props.open, async (now) => {
      if (!now) return;
      await nextTick();
      input.value?.focus();
    }, { immediate: true });
    // 输入法选字的回车不算
    const onKey = (e) => !e.isComposing && e.keyCode !== 229 && (e.preventDefault(), e.stopPropagation(), emit("done"));
    return { input, onKey, CARD };
  },
  template: `
    <input v-if="open" ref="input" :value="modelValue" type="text" class="ch-note__input" :placeholder="CARD.notePlaceholder" :aria-label="CARD.noteFor(name)" :disabled="busy"
           @input="$emit('update:modelValue', $event.target.value)" @keydown.enter="onKey" @keydown.esc="onKey">
    <button v-else type="button" class="ch-note" :aria-label="CARD.noteFor(name) + '：' + modelValue" :disabled="busy" @click="$emit('open')">{{ modelValue }}</button>`,
};
