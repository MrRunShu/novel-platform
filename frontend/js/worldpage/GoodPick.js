import { MARK } from "../labels/base.js";
import { ResultMark } from "../ui/index.js";

const SIDES = [
  { good: true, mark: "up", look: "wp-good" },
  { good: false, mark: "down", look: "wp-bad" },
];

// 状态对他有利还是不利，二选一。箭头加字，不只靠颜色。
export default {
  components: { ResultMark },
  props: { modelValue: Boolean },
  emits: ["update:modelValue"],
  setup: () => ({ SIDES, MARK }),
  template: `
    <span class="wp-kds"><button v-for="s in SIDES" :key="s.mark" type="button" class="wp-kd" :class="[s.look, { 'wp-on': modelValue === s.good }]"
      :aria-pressed="modelValue === s.good" @click="$emit('update:modelValue', s.good)"><ResultMark :kind="s.mark" />{{ MARK[s.mark] }}</button></span>`,
};
