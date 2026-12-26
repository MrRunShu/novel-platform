import { ROW } from "./labels.js";

// 左边标签右边字的几行，没有标签的占满一行；改已有东西的再加改前改后
export default {
  props: { rows: { type: Array, default: () => [] }, diff: { type: Array, default: () => [] } },
  setup: () => ({ ROW }),
  template: `
    <div v-for="(r, i) in rows" :key="i" class="ch-kv"><span v-if="r.label" class="ch-kv__k" :class="r.tone && 'ch-kv__k--' + r.tone">{{ r.label }}</span><span class="ch-kv__v">{{ r.text }}</span></div>
    <div v-for="(d, i) in diff" :key="'d' + i" class="ch-diff">
      <b v-if="d.name" class="ch-diff__name">{{ d.name }}</b>
      <div class="ch-kv"><span class="ch-kv__k">{{ ROW.before }}</span><span class="ch-kv__v ch-kv__v--old">{{ d.before || ROW.empty }}</span></div>
      <div class="ch-kv"><span class="ch-kv__k">{{ ROW.after }}</span><span class="ch-kv__v">{{ d.after || ROW.empty }}</span></div>
    </div>`,
};
