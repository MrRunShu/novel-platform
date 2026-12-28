import { COMMON } from "../labels/base.js";
import { CARD } from "./labels.js";
import { usePanel } from "./panelContext.js";

// 卡最下面一行：左边 查看、跳过，右边 还缺什么、别的办法（card.more：[{ key, text }]）、次按钮、主按钮
export default {
  props: { card: { type: Object, required: true }, busy: Boolean, skip: Boolean, blocked: Boolean, need: String, no: String, yes: String, busyText: String },
  emits: ["skip", "more", "no", "yes"],
  setup: () => ({ go: usePanel().go, COMMON, CARD }),
  template: `
    <div class="ch-acts">
      <button v-if="card.link" type="button" class="ui-lk ui-lk--s ch-acts__left" @click="go(card.link)">{{ COMMON.see }}</button>
      <button v-if="skip" type="button" class="ui-lk ui-lk--s ui-lk--gray ch-acts__left" :disabled="busy" @click="$emit('skip')">{{ CARD.skip }}</button>
      <span class="ui-sp"></span>
      <span v-if="need" class="ch-need">{{ need }}</span>
      <button v-for="m in card.more" :key="m.key" type="button" class="ui-b2" :disabled="busy" @click="$emit('more', m.key)">{{ m.text }}</button>
      <button v-if="no" type="button" class="ui-b2" :disabled="busy" @click="$emit('no')">{{ no }}</button>
      <button v-if="yes" type="button" class="ui-b1" :disabled="busy || blocked" @click="$emit('yes')">{{ busy ? busyText || COMMON.busy : yes }}</button>
    </div>`,
};
