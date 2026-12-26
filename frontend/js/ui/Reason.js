import { inject } from "vue";
import { COMMON } from "../labels/base.js";

// 没做成的原因。原因里叫他去「设置」的（没连模型、密钥不对），后面带一个点了就打开设置的按钮。
// openSettings 由最外层给（App.js）；没有就只写原因
export default {
  props: { text: { type: String, required: true } },
  setup: () => ({ openSettings: inject("openSettings", null), COMMON }),
  template: `{{ text }}<button v-if="openSettings && text.includes('「设置」')" type="button" class="ui-fix" @click.stop.prevent="openSettings('providers')">{{ COMMON.toSettings }}</button>`,
};
