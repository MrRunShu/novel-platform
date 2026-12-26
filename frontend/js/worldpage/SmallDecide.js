import { useWorld } from "./context.js";
import { PAGE } from "./labels.js";

// 小卡下面的「确认」「忽略」：AI 写的、待确认的条目、派系、人物都用它。target 是它的引用；revised 是原来就有、AI 改过的，不要的话退回原样，不是拿掉。默认插槽放在按钮前面。
export default {
  props: { target: { type: String, required: true }, revised: Boolean },
  setup() {
    const { decide, busyRef } = useWorld();
    return { decide, busyRef, PAGE };
  },
  template: `
    <div><slot />
      <button type="button" class="ui-lk wp-gold" :disabled="busyRef" @click="decide('accept', [target])">{{ revised ? PAGE.useNew : PAGE.confirm }}</button>
      <button type="button" class="ui-lk ui-lk--gray" :disabled="busyRef" :title="revised ? PAGE.useOldTip : PAGE.dropTip" @click="decide('reject', [target])">{{ revised ? PAGE.useOld : PAGE.ignore }}</button></div>`,
};
