import { TIERS } from "./labels.js";
import { tierRank } from "./book.js";

// 档位的菱形点：主角 4 个亮，往下一档少一个。
export default {
  props: { tier: { type: String, required: true } },
  setup: (props) => ({ on: (i) => i <= TIERS.length - tierRank(props.tier), size: TIERS.length }),
  template: `<span class="wp-pips" aria-hidden="true"><i v-for="i in size" :key="i" :class="{ 'wp-on': on(i) }"></i></span>`,
};
