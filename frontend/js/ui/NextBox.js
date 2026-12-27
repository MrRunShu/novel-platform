import { computed } from "vue";
import { COMMON } from "../labels/base.js";

// 聊天栏最上面常驻的那个框（画布 ChatNext）：现在只有左段「下一步」。整条是一个按钮，点了直接去做。
// step：{ state, small 小字, text 做什么, tip 停上去看的全名和缘由, button }；state 是
//   todo 该做的｜see AI 在别处干着，点了去看｜here 要他定的就在下面｜running AI 正在干（按钮是「停」）｜idle 没有能点的
export default {
  props: { step: { type: Object, required: true }, busy: Boolean },
  emits: ["go", "stop"],
  setup: (props) => ({ pressable: computed(() => ["todo", "see", "here"].includes(props.step.state)), COMMON }),
  template: `
    <section class="ui-next" :class="'ui-next--' + step.state" :aria-label="COMMON.nextStep">
      <component :is="pressable ? 'button' : 'div'" :type="pressable ? 'button' : null"
                 class="ui-next__seg" :title="step.tip" :disabled="step.state === 'todo' && busy ? true : null" @click="pressable && $emit('go')">
        <span class="ui-next__main" role="status"><small>{{ step.small }}</small><b class="ui-one">{{ step.text }}</b></span>
        <span v-if="step.state === 'todo' || step.state === 'see'" class="ui-next__go">{{ step.button }}<i aria-hidden="true">→</i></span>
        <span v-else-if="step.state === 'here'" class="ui-next__go ui-next__go--here">{{ step.button }}<i aria-hidden="true">↓</i></span>
        <button v-else-if="step.state === 'running'" type="button" class="ui-next__go ui-next__go--stop" :disabled="busy" @click="$emit('stop')">{{ step.button }}</button>
      </component>
    </section>`,
};
