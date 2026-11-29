import { ABILITIES } from "../../labels.js";

// 选中那一项的小结（只读）：向纲块靠拢——左边石墨绿竖线、淡底色，层名当小标题，右上"展开／引用"；双击也能展开。
export default {
  props: {
    layerName: { type: String, required: true },
    name: { type: String, required: true },
    text: { type: String, default: "" },
    tags: { type: Array, default: () => [] },
  },
  emits: ["open", "quote", "ask-ai"],
  setup: () => ({ L: ABILITIES, S: ABILITIES.summary }),
  template: `
    <div class="abil-sum" :aria-label="S.aria" :title="S.tip" @dblclick="$emit('open')">
      <span class="abil-sum__bar" aria-hidden="true"></span>
      <div class="abil-sum__bar-row">
        <span class="abil-sum__kicker">{{ layerName }}</span>
        <span class="abil-sum__space"></span>
        <button type="button" class="abil-pill" @click.stop="$emit('open')">{{ L.expand }}</button>
        <button type="button" class="abil-pill" @click.stop="$emit('quote')">{{ L.quote }}</button>
      </div>
      <span class="abil-sum__name" :title="name">{{ name }}</span>
      <span v-if="tags.length" class="abil-sum__tags"><span v-for="t in tags" :key="t" class="abil-sum__tag">{{ t }}</span></span>
      <p v-if="text.trim()" class="abil-sum__text">{{ text }}</p>
      <div v-else class="abil-sum__none">
        <span>{{ S.noText }}</span>
        <button type="button" class="abil-ai abil-ai--sm" @click.stop="$emit('ask-ai')">{{ S.askAi }}</button>
      </div>
    </div>`,
};
