import { computed, ref } from "vue";
import { ROUTE_REVIEW } from "../labels/stageRoute.js";
import { REVIEW } from "../review/labels.js";
import { MOST_ROUNDS } from "../review/model.js";

// 正在审的时候，路线图顶上那一条：第几轮、在干什么、停、直接看结果。
export default {
  props: {
    round: { type: Number, required: true },
    say: { type: String, default: "" }, // 空着就只写第几轮
    jobId: { type: String, default: "" }, // 能停的那件活；审完了、动画还在追是空
    stop: { type: Function, default: null }, // stop(活的 id) → Promise
    skippable: Boolean,
  },
  emits: ["skip"],
  setup(props) {
    // 停要等正在想的那一句回来才算完：这之前一直写着「正在停」
    const asked = ref("");
    const stopping = computed(() => !!asked.value && asked.value === props.jobId);
    async function halt() {
      asked.value = props.jobId;
      await props.stop(props.jobId).catch(() => (asked.value = ""));
    }
    return { stopping, halt, MOST_ROUNDS, REVIEW, ROUTE_REVIEW };
  },
  template: `
    <div class="sr-audit" :class="{ 'sr-audit--short': !say }">
      <span class="sr-audit__round">{{ REVIEW.round(round, MOST_ROUNDS) }}</span>
      <span v-if="say" class="sr-audit__say" :title="say">{{ say }}</span><span class="sr-audit__dots" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="sr-bar__gap"></span>
      <button v-if="jobId && stop" type="button" class="sr-act" :disabled="stopping" :data-tip="REVIEW.stopTip" @click="halt">{{ stopping ? REVIEW.stopping : REVIEW.stop }}</button>
      <button v-if="skippable" type="button" class="sr-act" :data-tip="ROUTE_REVIEW.skipTip" @click="$emit('skip')">{{ ROUTE_REVIEW.skip }}</button>
    </div>`,
};
