import { useTask } from "../ui/index.js";
import { REVIEW } from "../review/labels.js";

// 处理过的一条意见：翻旧账用。忽略过的建议能摆回来
export default {
  props: { row: { type: Object, required: true }, restore: { type: Function, required: true } }, // row 见 reviewModel.js 的 settledOf
  setup(props) {
    const { busy, error, run } = useTask();
    return { busy, error, putBack: () => run(props.restore), REVIEW };
  },
  template: `
    <div class="rv-old"><span>{{ row.text }}<small v-if="row.how">{{ row.how }}</small><small v-if="error" class="cp-it__error" role="alert">{{ error }}</small></span>
      <em>{{ REVIEW.state[row.state] || REVIEW[row.state] }}</em><button v-if="row.canRestore" type="button" class="cp-tb" :disabled="busy" @click="putBack">{{ REVIEW.restore }}</button></div>`,
};
