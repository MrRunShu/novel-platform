import { COMMON } from "../labels/base.js";
import { Reason, useTask } from "../ui/index.js";

// 底条「下一步」：一句话，右边最多两个按钮。写的入口只有这一条。写哪句话由 nextStep.js 算，这里只画。
// act(那个按钮) 要等的返回 Promise：等的时候按钮变灰，失败把原因写在那句话的位置。
export default {
  components: { Reason },
  props: { plan: { type: Object, required: true }, act: { type: Function, required: true } }, // plan：nextStep() 的结果
  setup: () => ({ ...useTask(), COMMON }),
  template: `
    <footer class="cp-next" :aria-label="COMMON.nextStep">
      <i v-if="plan.busy" class="cp-gold" aria-hidden="true"></i>
      <b class="ui-kick">{{ COMMON.nextStep }}</b>
      <span v-if="error" class="fm-warn" role="alert"><Reason :text="error" /></span>
      <span v-else class="cp-next__text" role="status">
        <span class="ui-one">{{ plan.text }}</span><span v-if="plan.hint" class="cp-next__hint ui-one">· {{ plan.hint }}</span></span>
      <span class="ui-sp"></span>
      <button v-for="a in plan.actions" :key="a.key" type="button" :class="a.primary ? 'ui-b1' : 'ui-b2'" :data-next="a.key" :disabled="busy"
              @click="run(() => act(a))">{{ a.label }}</button>
    </footer>`,
};
