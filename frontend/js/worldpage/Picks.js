// 几选一的一排胶囊（档位、归属、种类、前身），多了换行。
export default {
  props: { options: { type: Array, required: true }, modelValue: { default: null }, label: { type: String, required: true }, disabled: Boolean },
  emits: ["update:modelValue"],
  template: `
    <div class="wp-picks" role="radiogroup" :aria-label="label"><button v-for="o in options" :key="String(o.value)" type="button" class="wp-opt" :class="{ 'wp-on': modelValue === o.value }"
      role="radio" :aria-checked="modelValue === o.value" :disabled="disabled" @click="$emit('update:modelValue', o.value)">{{ o.label }}</button></div>`,
};
