import { isEnter } from "./context.js";
import { PAGE } from "./labels.js";
import Picks from "./Picks.js";
import RefInput from "./RefInput.js";

// 填写卡里的几栏（newForms.js 的 fields）：新建和修改力量体系都用它。直接改传进来的 now。
export default {
  components: { Picks, RefInput },
  props: { fields: { type: Array, required: true }, now: { type: Object, required: true }, busy: Boolean },
  emits: ["enter"],
  setup: () => ({ isEnter, PAGE }),
  template: `
    <div class="wp-newf">
      <div v-for="f in fields" :key="f.key" class="fm-f" :class="'wp-f' + f.span">
        <span class="fm-lb">{{ f.label }}<span v-if="f.required" class="fm-lb__req">{{ PAGE.required }}</span><span v-else class="fm-lb__opt">{{ f.hint || PAGE.optional }}</span></span>
        <input v-if="f.type === 'text'" v-model="now[f.key]" type="text" class="ui-in ui-in--work" :aria-label="f.label" :placeholder="f.placeholder || null"
               :disabled="busy" maxlength="80" @keydown="isEnter($event) && $emit('enter')">
        <RefInput v-else-if="f.type === 'ref'" v-model="now[f.key]" :tall="f.tall" :later="f.later" :label="f.label" :placeholder="f.placeholder" :disabled="busy" @enter="$emit('enter')" />
        <Picks v-else v-model="now[f.key]" :options="f.options" :label="f.label" :disabled="busy" />
        <span v-if="f.warn && f.warn(now)" class="fm-warn">{{ f.warn(now) }}</span>
      </div>
    </div>`,
};
