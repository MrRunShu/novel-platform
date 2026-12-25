// 切换条：几个互斥的选项排成一条。
export default {
  props: {
    options: { type: Array, required: true }, // [{ value, label, disabled }]
    modelValue: { default: null },
    label: { type: String, required: true }, // 读屏用的名字
    small: Boolean,
  },
  emits: ["update:modelValue"],
  template: `
    <span class="ui-seg" :class="{ 'ui-seg--s': small }" role="radiogroup" :aria-label="label">
      <button v-for="o in options" :key="o.value" type="button" class="ui-seg__opt" :class="{ 'ui-seg__opt--on': o.value === modelValue }"
              role="radio" :aria-checked="o.value === modelValue" :disabled="o.disabled"
              @click="o.value !== modelValue && $emit('update:modelValue', o.value)">{{ o.label }}</button>
    </span>`,
};
