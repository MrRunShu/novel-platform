import { COMMON } from "../labels/base.js";

// 一条提示：没做成的原因写在这里，点「知道了」收起。没有字就不出现。
export default {
  props: { text: { type: String, default: "" } },
  emits: ["close"],
  setup: () => ({ COMMON }),
  template: `
    <div v-if="text" class="ui-notice" role="alert"><span>{{ text }}</span>
      <button type="button" class="ui-lk ui-lk--s" @click="$emit('close')">{{ COMMON.dismiss }}</button></div>`,
};
