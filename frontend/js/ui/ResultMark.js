import { MARK } from "../labels/base.js";

const SIGN = { ok: "✓", bad: "✕", up: "↑", down: "↓" };

// 结果的记号：达成 ✓、未达成 ✕（实心圆）；新情况有利 ↑、不利 ↓（同色方框）。不只靠颜色，形状也不同。
export default {
  props: { kind: { type: String, required: true } }, // ok | bad | up | down
  setup: () => ({ SIGN, MARK }),
  template: `<i class="ui-mk" :class="'ui-mk--' + kind" role="img" :aria-label="MARK[kind]">{{ SIGN[kind] }}</i>`,
};
