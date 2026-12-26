import { COMMON } from "../labels/base.js";
import Reason from "./Reason.js";

// 一张表单最下面那一行：没存上的原因、还缺什么、「取消」和主按钮。等结果的时候两个按钮都灰。
// 放在 <form @submit.prevent> 里时主按钮就是提交；不在表单里就听它的 submit。默认插槽放在最左边。
export default {
  components: { Reason },
  props: {
    submit: { type: String, default: COMMON.save }, // 主按钮上的字
    busyText: { type: String, default: COMMON.saving },
    look: { type: String, default: "b1" }, // b1 平常｜ai 交给 AI｜del 删除
    busy: Boolean,
    error: { type: String, default: "" },
    need: { type: String, default: "" }, // 还缺什么；有就不能点
    small: Boolean,
  },
  emits: ["submit", "cancel"],
  setup: () => ({ COMMON }),
  template: `
    <span v-if="error" class="fm-warn" role="alert"><Reason :text="error" /></span>
    <div class="fm-acts">
      <slot /><span v-if="need" class="fm-need">{{ need }}</span><span class="ui-sp"></span>
      <button type="button" class="ui-b2" :class="{ 'ui-b2--s': small }" :disabled="busy" @click="$emit('cancel')">{{ COMMON.cancel }}</button>
      <button type="submit" :class="['ui-' + look, small && 'ui-' + look + '--s']" :disabled="busy || !!need" @click="$emit('submit')">{{ busy ? busyText : submit }}</button>
    </div>`,
};
