import { inject } from "vue";
import { COMMON } from "../labels/base.js";

const PAGES = [["「设置」", "providers"], ["「设置 → Skill」", "skills"]];

// 没做成的原因。原因里叫他去「设置」的（没连模型、密钥不对），后面带一个点了就打开设置的按钮。
// 说的是哪一页就开哪一页。openSettings 由最外层给（App.js）；没有就只写原因
export default {
  props: { text: { type: String, required: true } },
  setup: (props) => ({ openSettings: inject("openSettings", null), page: () => PAGES.find(([said]) => props.text.includes(said))?.[1], COMMON }),
  template: `{{ text }}<button v-if="openSettings && page()" type="button" class="ui-fix" @click.stop.prevent="openSettings(page())">{{ COMMON.toSettings }}</button>`,
};
