import { LINE_COLORS } from "../ui/index.js";
import { FORM } from "./labels.js";

const COLORS = LINE_COLORS.filter((c) => c.auto);

// 一排线色方块，挑一个
export default {
  props: { value: { type: String, default: "" }, disabled: Boolean },
  emits: ["pick"],
  setup: (props) => ({ COLORS, FORM, on: (c) => c.color.toLowerCase() === props.value.toLowerCase() }),
  template: `
    <span class="lp-colors" role="group" :aria-label="FORM.color">
      <button v-for="c in COLORS" :key="c.color" type="button" class="lp-color" :class="{ 'lp-color--on': on(c) }" :aria-pressed="on(c)" :disabled="disabled"
              :aria-label="on(c) ? FORM.currentColor(c.name) : c.name" :title="on(c) ? FORM.currentColor(c.name) : c.name" @click="$emit('pick', c.color)"><i :style="{ background: c.color }"></i></button>
    </span>`,
};
