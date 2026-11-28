import { ABILITIES } from "../../labels.js";

// 能力与规则页里"带胶囊开关的大框"：力量体系和规则共用。关掉开关整块折叠成一行（写过的内容都在），再点就展开。
export default {
  props: {
    title: { type: String, required: true },
    note: { type: String, default: "" }, // 标题后的小字（开着时）
    on: { type: Boolean, required: true },
    switchAria: { type: String, required: true },
  },
  emits: ["toggle"],
  setup: () => ({ L: ABILITIES }),
  template: `
    <section class="abil-mod" :class="{ 'abil-mod--off': !on }" :aria-label="title">
      <div class="abil-mod__head">
        <span class="abil-mod__title">{{ title }}</span>
        <span v-if="on && note" class="abil-mod__note">{{ note }}</span>
        <span v-if="!on" class="abil-mod__off">{{ L.switchOff }}</span>
        <button type="button" role="switch" class="abil-switch" :class="{ 'abil-switch--on': on }" :aria-checked="on" :aria-label="switchAria"
                :title="L.system.switchTip(on)" @click="$emit('toggle')"><span class="abil-switch__knob"></span></button>
      </div>
      <slot v-if="on" />
    </section>`,
};
