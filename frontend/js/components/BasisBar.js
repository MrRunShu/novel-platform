import { formatNumber } from "../format.js";

// "依据"一行：这一章是照什么写的。每一项双击跳到对应的内容；target 只显示，不能点。
export default {
  props: {
    items: { type: Array, required: true }, // [{text, tip}]
    target: { type: Number, default: null }, // 本章目标字数
  },
  emits: ["jump"],
  setup: () => ({ formatNumber }),
  template: `
    <div class="basis">
      <span class="basis__label">依据</span>
      <button v-for="(b, i) in items" :key="b.text" type="button" class="basis__item lit" :title="b.tip"
              @dblclick="$emit('jump', i)" @keydown.enter.prevent="$emit('jump', i)">{{ b.text }}</button>
      <span v-if="target" class="basis__target">本章目标约 {{ formatNumber(target) }} 字</span>
    </div>`,
};
