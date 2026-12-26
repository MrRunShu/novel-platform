import { useWorld } from "./context.js";
import { PAGE } from "./labels.js";

// 小卡下面的「留下」「删除」：AI 写的、改过的条目、派系、人物都用它。target 是它的引用；revised 是原来就有、AI 改过的。默认插槽放在按钮前面。
export default {
  props: { target: { type: String, required: true }, revised: Boolean },
  setup() {
    const { decide, discard, busyRef } = useWorld();
    return { decide, discard, busyRef, PAGE };
  },
  template: `
    <div><slot />
      <button type="button" class="ui-lk wp-gold" :disabled="busyRef" @click="decide('accept', [target])">{{ PAGE.keep }}</button>
      <button type="button" class="ui-lk ui-lk--gray" :disabled="busyRef" :title="PAGE.dropTip" @click="discard(target, revised)">{{ PAGE.remove }}</button></div>`,
};
